# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.query_builder.functions import Coalesce
from frappe.utils import date_diff, flt, nowdate

from upande_ppe.ppe_management.report.common import apply, col, link, prepare


def execute(filters=None):
	filters = prepare(filters)
	ai = frappe.qb.DocType("PPE Assignment Item")
	pa = frappe.qb.DocType("PPE Assignment")
	q = (
		frappe.qb.from_(ai)
		.join(pa)
		.on(ai.parent == pa.name)
		.select(
			pa.name.as_("ppe_assignment"),
			pa.posting_date,
			pa.employee,
			pa.employee_name,
			pa.department,
			pa.assignment_type,
			Coalesce(ai.warehouse, pa.issue_warehouse).as_("issue_warehouse"),
			pa.material_request,
			pa.purchase_material_request,
			ai.item_code,
			ai.item_name,
			ai.qty,
			ai.issued_qty,
		)
		.where((pa.docstatus == 1) & pa.status.isin(["Approved", "Partly Issued"]) & (ai.qty > ai.issued_qty))
		.orderby(pa.posting_date)
	)
	q = apply(
		q,
		filters,
		assignment=pa,
		company=pa.company,
		employee=pa.employee,
		date=pa.posting_date,
		item_group=ai.item_group,
		item=ai.item_code,
	)
	data = q.run(as_dict=True)

	bins = {}
	keys = {(r.item_code, r.issue_warehouse) for r in data}
	for item_code, warehouse in keys:
		bins[(item_code, warehouse)] = flt(
			frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty")
		)

	# Allocate stock in date order, so the oldest requests are covered first
	remaining = dict(bins)
	today = nowdate()
	for r in data:
		r.pending_qty = flt(r.qty) - flt(r.issued_qty)
		key = (r.item_code, r.issue_warehouse)
		r.available_qty = bins.get(key, 0)
		covered = min(max(remaining.get(key, 0), 0), r.pending_qty)
		remaining[key] = remaining.get(key, 0) - covered
		r.shortage = r.pending_qty - covered
		r.days_pending = date_diff(today, r.posting_date)

	columns = [
		link("ppe_assignment", "Assignment", "PPE Assignment", 160),
		col("posting_date", "Date", "Date", 100),
		col("days_pending", "Days Pending", "Int", 100),
		link("employee", "Employee", "Employee", 110),
		col("employee_name", "Employee Name", width=160),
		link("department", "Department", "Department", 130),
		link("item_code", "Item", "Item", 140),
		col("item_name", "Item Name", width=160),
		col("pending_qty", "Pending Qty", "Float", 100),
		link("issue_warehouse", "Warehouse", "Warehouse", 140),
		col("available_qty", "In Stock", "Float", 90),
		col("shortage", "Shortage", "Float", 90),
		link("material_request", "Material Request", "Material Request", 160),
		link("purchase_material_request", "Purchase Request", "Material Request", 160),
	]
	summary = [
		{
			"value": len({r.ppe_assignment for r in data}),
			"label": _("Assignments Waiting"),
			"datatype": "Int",
		},
		{"value": sum(r.pending_qty for r in data), "label": _("Qty to Issue"), "datatype": "Float"},
		{
			"value": sum(1 for r in data if r.shortage > 0),
			"label": _("Lines Short of Stock"),
			"datatype": "Int",
			"indicator": "Red",
		},
	]
	return columns, data, None, None, summary
