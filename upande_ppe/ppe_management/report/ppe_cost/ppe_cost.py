# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import flt

from upande_ppe.ppe_management.report.common import apply, col, prepare

GROUP_KEYS = {
	"Employee": ("employee", "Employee"),
	"Designation": ("designation", "Designation"),
	"Department": ("department", "Department"),
	"Item Group": ("item_group", "Item Group"),
	"Item": ("item_code", "Item"),
}


def execute(filters=None):
	filters = prepare(filters)
	key, options = GROUP_KEYS[filters.get("group_by") or "Department"]

	groups = {}

	def bucket(r):
		k = r.get(key) or _("Not Set")
		g = groups.setdefault(
			k,
			frappe._dict(
				group=k, employees=set(), issued_qty=0, issued_value=0, repair_cost=0, cleaning_cost=0
			),
		)
		if key == "employee":
			g.employee_name = r.employee_name
		if r.employee:
			g.employees.add(r.employee)
		return g

	for r in get_issues(filters):
		g = bucket(r)
		g.issued_qty += flt(r.qty)
		g.issued_value += flt(r.value)
	for r in get_service_costs(filters, "PPE Repair", "PPE Repair Item", "repair_date"):
		bucket(r).repair_cost += flt(r.value)
	for r in get_service_costs(filters, "PPE Cleaning", "PPE Cleaning Item", "collection_date"):
		bucket(r).cleaning_cost += flt(r.value)

	data = []
	for g in sorted(groups.values(), key=lambda g: -(g.issued_value + g.repair_cost + g.cleaning_cost)):
		g.headcount = len(g.employees)
		g.total_cost = g.issued_value + g.repair_cost + g.cleaning_cost
		g.cost_per_head = flt(g.total_cost / g.headcount, 2) if g.headcount else 0
		del g["employees"]
		data.append(g)

	columns = [
		{
			"fieldname": "group",
			"label": _(filters.get("group_by") or "Department"),
			"fieldtype": "Link",
			"options": options,
			"width": 200,
		}
	]
	if key == "employee":
		columns.append(col("employee_name", "Employee Name", width=180))
	# Headcount and cost per head describe groups of people, not one person or an item
	per_head = key in ("department", "designation") and not filters.get("employee")
	columns += [col("headcount", "Headcount", "Int", 100)] if per_head else []
	columns += [
		col("issued_qty", "Issued Qty", "Float", 100),
		col("issued_value", "Issued Value", "Currency", 130),
		col("repair_cost", "Repair Cost", "Currency", 120),
		col("cleaning_cost", "Cleaning Cost", "Currency", 120),
		col("total_cost", "Total Cost", "Currency", 130),
	]
	columns += [col("cost_per_head", "Cost per Head", "Currency", 120)] if per_head else []

	issued = sum(g.issued_value for g in data)
	repairs = sum(g.repair_cost for g in data)
	cleaning = sum(g.cleaning_cost for g in data)
	if key == "employee" or filters.get("employee"):
		# Per person a ranking means nothing at scale: show what the cost is made of
		chart = {
			"data": {"labels": [_("Issued"), _("Repairs"), _("Cleaning")], "datasets": [{"values": [issued, repairs, cleaning]}]},
			"type": "donut",
			"colors": ["#2490ef", "#ecad4b", "#29cd42"],
			"fieldtype": "Currency",
		}
	else:
		top = data[:10]
		chart = {
			"title": _("Top {0} by cost").format(len(top)),
			"data": {
				"labels": [str(g.group) for g in top],
				"datasets": [
					{"name": _("Issued"), "values": [g.issued_value for g in top]},
					{"name": _("Repair"), "values": [g.repair_cost for g in top]},
					{"name": _("Cleaning"), "values": [g.cleaning_cost for g in top]},
				],
			},
			"type": "bar",
			"barOptions": {"stacked": 1},
			"colors": ["#2490ef", "#ecad4b", "#29cd42"],  # Issued, Repair, Cleaning
			"fieldtype": "Currency",
		}
	total = issued + repairs + cleaning
	summary = [
		{"value": total, "label": _("Total PPE Cost"), "datatype": "Currency", "indicator": "Blue"},
		{"value": issued, "label": _("Issued"), "datatype": "Currency"},
		{"value": repairs, "label": _("Repairs"), "datatype": "Currency"},
		{"value": cleaning, "label": _("Cleaning"), "datatype": "Currency"},
	]
	if not filters.get("employee"):
		heads = len(set(get_all_employees(filters)))
		summary.append({"value": flt(total / heads, 2) if heads else 0, "label": _("Cost per Head"), "datatype": "Currency"})
	return columns, data, None, chart, summary


def get_issues(filters):
	ai = frappe.qb.DocType("PPE Assignment Item")
	pa = frappe.qb.DocType("PPE Assignment")
	q = (
		frappe.qb.from_(ai)
		.join(pa)
		.on(ai.parent == pa.name)
		.select(
			pa.employee,
			pa.employee_name,
			pa.department,
			pa.designation,
			ai.item_group,
			ai.item_code,
			ai.issued_qty.as_("qty"),
			ai.amount.as_("value"),
		)
		.where((pa.docstatus == 1) & (ai.issued_qty > 0))
	)
	q = apply(
		q,
		filters,
		assignment=pa,
		company=pa.company,
		employee=pa.employee,
		date=ai.issue_date,
		item_group=ai.item_group,
		item=ai.item_code,
	)
	return q.run(as_dict=True)


def get_service_costs(filters, parent_doctype, child_doctype, date_field):
	"""Repair / cleaning line costs, attributed through the holding's assignment snapshot."""
	child = frappe.qb.DocType(child_doctype)
	parent = frappe.qb.DocType(parent_doctype)
	pa = frappe.qb.DocType("PPE Assignment")
	item = frappe.qb.DocType("Item")
	q = (
		frappe.qb.from_(child)
		.join(parent)
		.on(child.parent == parent.name)
		.join(pa)
		.on(child.ppe_assignment == pa.name)
		.left_join(item)
		.on(child.item_code == item.name)
		.select(
			child.employee,
			pa.employee_name,
			pa.department,
			pa.designation,
			item.item_group,
			child.item_code,
			child.line_cost.as_("value"),
		)
		.where((parent.docstatus == 1) & (child.line_cost > 0))
	)
	q = apply(
		q,
		filters,
		assignment=pa,
		company=parent.company,
		employee=child.employee,
		date=parent[date_field],
		item_group=item.item_group,
		item=child.item_code,
	)
	return q.run(as_dict=True)


def get_all_employees(filters):
	pa = frappe.qb.DocType("PPE Assignment")
	ai = frappe.qb.DocType("PPE Assignment Item")
	q = (
		frappe.qb.from_(ai)
		.join(pa)
		.on(ai.parent == pa.name)
		.select(pa.employee)
		.distinct()
		.where((pa.docstatus == 1) & (ai.issued_qty > 0))
	)
	q = apply(
		q,
		filters,
		assignment=pa,
		company=pa.company,
		employee=pa.employee,
		date=ai.issue_date,
		item_group=ai.item_group,
		item=ai.item_code,
	)
	return [r[0] for r in q.run()]
