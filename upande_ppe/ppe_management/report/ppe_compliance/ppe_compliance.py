# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import nowdate

from upande_ppe.ppe_management.doctype.ppe_kit.ppe_kit import get_matching_kits
from upande_ppe.ppe_management.report.common import col, item_groups, link, prepare, selected_items
from upande_ppe.ppe_management.utils import ACTIVE_HOLDING_STATUSES

ISSUES = ("Missing", "Expired", "Unacknowledged")


def execute(filters=None):
	filters = prepare(filters)
	emp_filters = {"status": "Active"}
	for f in ("company", "department", "designation", "branch"):
		if filters.get(f):
			emp_filters[f] = filters[f]
	if filters.get("employee"):
		emp_filters["name"] = filters.employee
	employees = frappe.get_all(
		"Employee",
		filters=emp_filters,
		fields=[
			"name",
			"employee_name",
			"company",
			"department",
			"designation",
			"branch",
			"employment_type",
			"gender",
		],
	)
	groups = set(item_groups(filters.get("item_group")) or [])
	holdings = get_holdings([e.name for e in employees])

	kit_cache, data = {}, []
	for emp in employees:
		held = holdings.get(emp.name, [])
		held_keys = {h.item_code for h in held} | {h.variant_of for h in held if h.variant_of}

		kit, base = get_matching_kits(emp, emp.company)
		for kit_name in filter(None, (base, kit)):
			if kit_name not in kit_cache:
				kit_cache[kit_name] = frappe.get_all(
					"PPE Kit Item",
					# Disposables are consumed on issue, never "held": not counted as missing
					filters={"parent": kit_name, "parenttype": "PPE Kit", "requirement": "Mandatory", "disposable": 0},
					fields=["item_code", "item_group"],
				)
			for line in kit_cache[kit_name]:
				if groups and line.item_group not in groups:
					continue
				if line.item_code not in held_keys:
					data.append(
						row(emp, "Missing", line.item_code, _("Mandatory in kit {0}").format(kit_name))
					)
					held_keys.add(line.item_code)

		for h in held:
			if h.holding_status == "Expired" and (not groups or h.item_group in groups):
				data.append(
					row(
						emp,
						"Expired",
						h.item_code,
						_("Expired on {0}").format(frappe.format(h.expiry_date, "Date")),
						h.parent,
					)
				)

	data += get_unacknowledged(filters, {e.name: e for e in employees})
	items = selected_items(filters)
	if items:  # one item: only its rows (unacknowledged assignments are not about one item)
		data = [r for r in data if r.item_code in items]

	columns = [
		link("employee", "Employee", "Employee", 120),
		col("employee_name", "Employee Name", width=170),
		link("department", "Department", "Department", 140),
		link("designation", "Designation", "Designation", 140),
		col("issue", "Issue", width=130),
		link("item_code", "Item", "Item", 160),
		col("detail", "Detail", width=240),
		link("ppe_assignment", "Assignment", "PPE Assignment", 160),
	]
	counts = {i: sum(1 for r in data if r.issue == i) for i in ISSUES}
	summary = [
		{
			"value": len({r.employee for r in data}),
			"label": _("Employees Non-Compliant"),
			"datatype": "Int",
			"indicator": "Red",
		},
		{"value": len(employees), "label": _("Employees Checked"), "datatype": "Int"},
	] + [{"value": counts[i], "label": _(i), "datatype": "Int"} for i in ISSUES]
	chart = {
		"data": {"labels": [_(i) for i in ISSUES], "datasets": [{"values": [counts[i] for i in ISSUES]}]},
		"type": "pie",
		"colors": ["#e03636", "#ecad4b", "#2490ef"],
	}
	return columns, data, None, chart, summary


def row(emp, issue, item_code, detail, assignment=None):
	return frappe._dict(
		employee=emp.name,
		employee_name=emp.employee_name,
		department=emp.department,
		designation=emp.designation,
		issue=issue,
		item_code=item_code,
		detail=detail,
		ppe_assignment=assignment,
	)


def get_holdings(employees):
	if not employees:
		return {}
	rows = frappe.db.sql(
		"""select a.employee, ai.parent, ai.item_code, ai.item_group, ai.holding_status, ai.expiry_date, i.variant_of
		from `tabPPE Assignment Item` ai
		join `tabPPE Assignment` a on a.name = ai.parent
		join `tabItem` i on i.name = ai.item_code
		where a.docstatus = 1 and ai.issued_qty > 0 and ai.holding_status in %(statuses)s
		and a.employee in %(employees)s""",
		{"statuses": ACTIVE_HOLDING_STATUSES, "employees": employees},
		as_dict=True,
	)
	out = {}
	for r in rows:
		out.setdefault(r.employee, []).append(r)
	return out


def get_unacknowledged(filters, employees):
	rows = frappe.get_all(
		"PPE Assignment",
		filters={
			"docstatus": 1,
			"acknowledgement_status": "Pending",
			"acknowledgement_due_date": ["<", nowdate()],
			"employee": ["in", list(employees) or [""]],
		},
		fields=["name", "employee", "acknowledgement_due_date"],
	)
	return [
		row(
			employees[r.employee],
			"Unacknowledged",
			None,
			_("Acknowledgement was due {0}").format(frappe.format(r.acknowledgement_due_date, "Date")),
			r.name,
		)
		for r in rows
	]
