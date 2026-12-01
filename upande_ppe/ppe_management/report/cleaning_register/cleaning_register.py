# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""PPE cleaning in one report.

- Batches: each cleaning with its status, turnaround, items still out and cost.
- Defects: each item with a defect noted at collection or return, and who is answerable.
"""

import frappe
from frappe import _
from frappe.utils import date_diff, flt, getdate, nowdate

from upande_ppe.ppe_management.report.common import apply, col, item_groups, link, prepare, selected_items

OUT_STATUSES = ("Collected", "Cleaning in Progress", "Cleaned")
RESPONSIBILITY = ("Pre-existing", "Arose During Cleaning", "Cleared During Cleaning")


def execute(filters=None):
	filters = prepare(filters)
	return defects(filters) if filters.get("view") == "Defects" else batches(filters)


def batches(filters):
	conditions = ["c.docstatus = 1", "c.collection_date between %(from_date)s and %(to_date)s"]
	if filters.get("company"):
		conditions.append("c.company = %(company)s")
	if filters.get("status"):
		conditions.append("c.status = %(status)s")
	for f in ("department", "designation", "branch"):
		if filters.get(f):
			conditions.append(f"a.{f} = %({f})s")
	if filters.get("employee"):
		conditions.append("ci.employee = %(employee)s")
	groups = item_groups(filters.get("item_group"))
	if groups:
		conditions.append("i.item_group in %(groups)s")
		filters.groups = groups
	items = selected_items(filters)
	if items:
		conditions.append("ci.item_code in %(items)s")
		filters["items"] = items

	rows = frappe.db.sql(
		f"""select c.name, c.status, c.collection_date, c.expected_return_date, c.cleaned_by,
			coalesce(c.service_provider, c.cleaner_name, c.cleaner) as cleaner, c.total_cleaning_cost,
			ci.employee, ci.line_status, ci.line_cost, ci.returned_on
		from `tabPPE Cleaning Item` ci
		join `tabPPE Cleaning` c on c.name = ci.parent
		left join `tabPPE Assignment` a on a.name = ci.ppe_assignment
		left join `tabItem` i on i.name = ci.item_code
		where {" and ".join(conditions)}
		order by c.collection_date desc""",
		filters,
		as_dict=True,
	)

	docs = {}
	today = getdate(nowdate())
	for r in rows:
		d = docs.setdefault(
			r.name,
			frappe._dict(
				ppe_cleaning=r.name,
				status=r.status,
				collection_date=r.collection_date,
				expected_return_date=r.expected_return_date,
				cleaned_by=r.cleaned_by,
				cleaner=r.cleaner,
				item_count=0,
				items_out=0,
				employees=set(),
				cost=0,
				completed_on=None,
			),
		)
		d.item_count += 1
		d.items_out += 1 if r.line_status in OUT_STATUSES else 0
		d.employees.add(r.employee)
		d.cost += flt(r.line_cost)
		if r.returned_on and (not d.completed_on or getdate(r.returned_on) > d.completed_on):
			d.completed_on = getdate(r.returned_on)

	data = []
	for d in docs.values():
		done = d.status == "Returned to Employees"
		end = d.completed_on if done and d.completed_on else today
		d.turnaround_days = date_diff(end, d.collection_date)
		d.overdue = (
			1 if d.expected_return_date and not done and getdate(d.expected_return_date) < today else 0
		)
		d.employee_count = len(d.employees)
		d.cost_per_employee = flt(d.cost / d.employee_count, 2) if d.employee_count else 0
		if not done:
			d.completed_on = None
		del d["employees"]
		data.append(d)

	columns = [
		link("ppe_cleaning", "Cleaning", "PPE Cleaning", 150),
		col("status", "Status", width=170),
		col("collection_date", "Collected", "Date", 100),
		col("expected_return_date", "Expected Back", "Date", 110),
		col("completed_on", "Completed", "Date", 100),
		col("turnaround_days", "Turnaround (Days)", "Int", 130),
		col("overdue", "Overdue", "Check", 80),
		col("cleaned_by", "Cleaned By", width=110),
		col("cleaner", "Cleaner / Service", width=160),
		col("employee_count", "Employees", "Int", 90),
		col("item_count", "Items", "Int", 70),
		col("items_out", "Still Out", "Int", 80),
		col("cost", "Cost", "Currency", 110),
		col("cost_per_employee", "Cost per Employee", "Currency", 130),
	]
	finished = [d.turnaround_days for d in data if d.status == "Returned to Employees"]
	summary = [
		{"value": sum(d.items_out for d in data), "label": _("Items Out for Cleaning"), "datatype": "Int"},
		{
			"value": sum(d.overdue for d in data),
			"label": _("Overdue Batches"),
			"datatype": "Int",
			"indicator": "Red",
		},
		{
			"value": flt(sum(finished) / len(finished), 1) if finished else 0,
			"label": _("Avg Turnaround (Days)"),
			"datatype": "Float",
		},
		{"value": sum(d.cost for d in data), "label": _("Cleaning Cost"), "datatype": "Currency"},
	]
	return columns, data, None, None, summary


def defects(filters):
	c = frappe.qb.DocType("PPE Cleaning")
	ci = frappe.qb.DocType("PPE Cleaning Item")
	pa = frappe.qb.DocType("PPE Assignment")
	q = (
		frappe.qb.from_(ci)
		.join(c)
		.on(ci.parent == c.name)
		.left_join(pa)
		.on(ci.ppe_assignment == pa.name)
		.select(
			c.name.as_("ppe_cleaning"),
			c.collection_date,
			c.cleaned_by,
			c.cleaner,
			c.cleaner_name,
			c.service_provider,
			ci.employee,
			ci.employee_name,
			pa.department,
			ci.item_code,
			ci.item_name,
			ci.bag_tag_no,
			ci.received_condition,
			ci.received_remarks,
			ci.return_condition,
			ci.return_remarks,
			ci.defect_responsibility,
			ci.ppe_inspection,
			ci.ppe_repair,
		)
		.where(
			(c.docstatus == 1)
			& ((ci.received_condition == "Defect Noted") | (ci.return_condition == "Defect Noted"))
		)
		.orderby(c.collection_date, order=frappe.qb.desc)
	)
	if filters.get("defect_responsibility"):
		q = q.where(ci.defect_responsibility == filters.defect_responsibility)
	q = apply(
		q,
		filters,
		assignment=pa,
		company=c.company,
		employee=ci.employee,
		date=c.collection_date,
		item=ci.item_code,
	)
	data = q.run(as_dict=True)
	for r in data:
		r.handled_by = r.service_provider or r.cleaner_name or r.cleaner

	columns = [
		link("ppe_cleaning", "Cleaning", "PPE Cleaning", 150),
		col("collection_date", "Collected", "Date", 100),
		link("employee", "Employee", "Employee", 110),
		col("employee_name", "Employee Name", width=150),
		link("department", "Department", "Department", 130),
		col("item_name", "Item", width=160),
		col("bag_tag_no", "Bag / Tag", width=90),
		col("received_condition", "At Collection", width=110),
		col("received_remarks", "Collection Remarks", width=180),
		col("return_condition", "At Return", width=110),
		col("return_remarks", "Return Remarks", width=180),
		col("defect_responsibility", "Responsibility", width=170),
		col("handled_by", "Cleaner / Service", width=150),
		link("ppe_inspection", "Inspection", "PPE Inspection", 140),
		link("ppe_repair", "Repair", "PPE Repair", 140),
	]
	counts = [sum(1 for r in data if r.defect_responsibility == x) for x in RESPONSIBILITY]
	chart = {
		"data": {"labels": [_(x) for x in RESPONSIBILITY], "datasets": [{"values": counts}]},
		"type": "pie",
		"colors": ["#8d99a6", "#e03636", "#29cd42"],
	}
	summary = [
		{
			"value": c,
			"label": _(x),
			"datatype": "Int",
			"indicator": "Red" if x == "Arose During Cleaning" else "Grey",
		}
		for x, c in zip(RESPONSIBILITY, counts, strict=True)
	]
	return columns, data, None, chart, summary
