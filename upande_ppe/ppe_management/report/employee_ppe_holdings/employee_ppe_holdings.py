# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import date_diff, nowdate

from upande_ppe.ppe_management.print_utils import get_size_label
from upande_ppe.ppe_management.report.common import apply, col, link, prepare
from upande_ppe.ppe_management.utils import ACTIVE_HOLDING_STATUSES


def execute(filters=None):
	# A snapshot of what people hold now, so the period filters are not applied
	filters = prepare(filters)
	statuses = (
		frappe.parse_json(filters.get("status")) if filters.get("status") else list(ACTIVE_HOLDING_STATUSES)
	)

	ai = frappe.qb.DocType("PPE Assignment Item")
	pa = frappe.qb.DocType("PPE Assignment")
	ins = frappe.qb.DocType("PPE Inspection")
	q = (
		frappe.qb.from_(ai)
		.join(pa)
		.on(ai.parent == pa.name)
		.left_join(ins)
		.on(ai.next_inspection == ins.name)
		.select(
			pa.employee,
			pa.employee_name,
			pa.department,
			pa.designation,
			ai.item_code,
			ai.item_name,
			ai.item_group,
			ai.size,
			(ai.issued_qty - ai.returned_qty).as_("qty"),  # still with the employee
			ai.issue_date,
			ai.expiry_date,
			ai.holding_status,
			ins.scheduled_date.as_("next_inspection"),
			pa.name.as_("ppe_assignment"),
		)
		.where((pa.docstatus == 1) & (ai.issued_qty > 0) & ai.holding_status.isin(statuses))
		.orderby(pa.employee_name)
		.orderby(ai.expiry_date)
	)
	q = apply(q, filters, assignment=pa, company=pa.company, employee=pa.employee, item_group=ai.item_group, item=ai.item_code)
	data = q.run(as_dict=True)

	today = nowdate()
	for r in data:
		r.size = r.size or get_size_label(r.item_code)
		r.days_to_expiry = date_diff(r.expiry_date, today) if r.expiry_date else None

	columns = [
		link("employee", "Employee", "Employee", 120),
		col("employee_name", "Employee Name", width=170),
		link("department", "Department", "Department", 140),
		link("item_code", "Item", "Item", 150),
		col("item_name", "Item Name", width=170),
		col("size", "Size", width=70),
		col("qty", "Qty", "Float", 70),
		col("issue_date", "Issued", "Date", 100),
		col("expiry_date", "Expires", "Date", 100),
		col("days_to_expiry", "Days to Expiry", "Int", 110),
		col("holding_status", "Status", width=150),
		col("next_inspection", "Next Inspection", "Date", 120),
		link("ppe_assignment", "Assignment", "PPE Assignment", 160),
	]
	summary = [
		{"value": len({r.employee for r in data}), "label": _("Employees"), "datatype": "Int"},
		{"value": len(data), "label": _("Holdings"), "datatype": "Int"},
		{
			"value": sum(1 for r in data if r.holding_status == "Expired"),
			"label": _("Expired"),
			"datatype": "Int",
			"indicator": "Red",
		},
		{
			"value": sum(1 for r in data if r.holding_status == "Due for Replacement"),
			"label": _("Due for Replacement"),
			"datatype": "Int",
			"indicator": "Orange",
		},
	]
	return columns, data, None, None, summary
