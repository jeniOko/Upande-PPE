# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import flt

from upande_ppe.ppe_management.report.common import col, item_groups, link, prepare, selected_items


def execute(filters=None):
	filters = prepare(filters)
	conditions = [
		"x.docstatus < 2",
		# Open clearances always show; closed ones by relieving date
		"(x.status in ('Draft', 'Pending Return', 'Partly Returned', 'Pending Recovery')"
		" or coalesce(x.relieving_date, date(x.creation)) between %(from_date)s and %(to_date)s)",
	]
	for f in ("company", "department", "designation", "status"):
		if filters.get(f):
			conditions.append(f"x.{f} = %({f})s")
	if filters.get("employee"):
		conditions.append("x.employee = %(employee)s")
	if filters.get("branch"):
		conditions.append("e.branch = %(branch)s")
	item_condition = ""
	groups = item_groups(filters.get("item_group"))
	if groups:
		filters.groups = groups
		item_condition = "and i.item_group in %(groups)s"
	items = selected_items(filters)
	if items:
		filters["items"] = items
		item_condition += " and ci.item_code in %(items)s"

	clearances = frappe.db.sql(
		f"""select x.name, x.employee, x.employee_name, x.department, x.designation, x.status,
			x.relieving_date, x.employee_separation, x.amount_to_recover, x.approved_amount,
			x.recovered_amount, x.charge_status
		from `tabPPE Exit Clearance` x
		left join `tabEmployee` e on e.name = x.employee
		where {" and ".join(conditions)}
		order by x.relieving_date desc""",
		filters,
		as_dict=True,
	)
	if not clearances:
		return get_columns(), [], None, None, []

	lines = frappe.db.sql(
		f"""select ci.parent, ci.return_outcome, ci.qty, ci.write_off_reason
		from `tabPPE Exit Clearance Item` ci
		left join `tabItem` i on i.name = ci.item_code
		where ci.parent in %(names)s {item_condition}""",
		dict(filters, names=[c.name for c in clearances]),
		as_dict=True,
	)
	by_parent = {}
	for line in lines:
		by_parent.setdefault(line.parent, []).append(line)

	data = []
	for c in clearances:
		rows = by_parent.get(c.name, [])
		if item_condition and not rows:
			continue  # filtered by item or item group: only clearances that hold it
		if groups and not rows:
			continue
		c.items = len(rows)
		c.returned = sum(1 for r in rows if r.return_outcome in ("Return to Store", "Send for Disposal"))
		c.not_returned = sum(1 for r in rows if r.return_outcome == "Not Returned")
		c.written_off = sum(1 for r in rows if r.return_outcome == "Written Off")
		c.open_items = sum(1 for r in rows if not r.return_outcome)
		c.waived = flt(c.amount_to_recover) if c.charge_status == "Waived" else 0
		c.write_off_reasons = "; ".join(sorted({r.write_off_reason for r in rows if r.write_off_reason}))
		data.append(c)

	summary = [
		{
			"value": sum(1 for c in data if c.status in ("Draft", "Pending Return", "Partly Returned", "Pending Recovery")),
			"label": _("Open Clearances"),
			"datatype": "Int",
			"indicator": "Orange",
		},
		{
			"value": sum(c.not_returned for c in data),
			"label": _("Items Not Returned"),
			"datatype": "Int",
			"indicator": "Red",
		},
		{
			"value": sum(flt(c.amount_to_recover) for c in data),
			"label": _("To Recover"),
			"datatype": "Currency",
		},
		{
			"value": sum(flt(c.recovered_amount) for c in data),
			"label": _("Recovered"),
			"datatype": "Currency",
		},
		{"value": sum(c.waived for c in data), "label": _("Waived"), "datatype": "Currency"},
	]
	return get_columns(), data, None, None, summary


def get_columns():
	return [
		link("name", "Clearance", "PPE Exit Clearance", 150),
		link("employee", "Employee", "Employee", 110),
		col("employee_name", "Employee Name", width=150),
		link("department", "Department", "Department", 130),
		link("employee_separation", "Separation", "Employee Separation", 140),
		col("relieving_date", "Relieving Date", "Date", 110),
		col("status", "Status", width=120),
		col("items", "Items", "Int", 70),
		col("returned", "Returned", "Int", 80),
		col("not_returned", "Not Returned", "Int", 100),
		col("written_off", "Written Off", "Int", 90),
		col("open_items", "Open", "Int", 70),
		col("amount_to_recover", "To Recover", "Currency", 110),
		col("approved_amount", "Approved", "Currency", 110),
		col("recovered_amount", "Recovered", "Currency", 110),
		col("waived", "Waived", "Currency", 100),
		col("charge_status", "Charge Status", width=130),
		col("write_off_reasons", "Write-off Reasons", width=220),
	]
