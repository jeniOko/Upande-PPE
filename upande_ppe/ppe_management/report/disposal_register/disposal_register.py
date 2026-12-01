# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import flt

from upande_ppe.ppe_management.report.common import apply, col, link, prepare


def execute(filters=None):
	filters = prepare(filters)
	d = frappe.qb.DocType("PPE Disposal")
	di = frappe.qb.DocType("PPE Disposal Item")
	pa = frappe.qb.DocType("PPE Assignment")
	q = (
		frappe.qb.from_(di)
		.join(d)
		.on(di.parent == d.name)
		.left_join(pa)
		.on(di.ppe_assignment == pa.name)
		.select(
			d.name.as_("ppe_disposal"),
			d.disposal_date,
			d.disposer,
			d.disposal_method,
			d.waste_transfer_note_no,
			d.disposal_certificate,
			d.stock_entry,
			di.item_code,
			di.item_name,
			di.qty,
			di.employee,
			di.employee_name,
			pa.department,
			di.ppe_assignment,
			di.ppe_inspection,
			di.warehouse,
		)
		.where(d.docstatus == 1)
		.orderby(d.disposal_date, order=frappe.qb.desc)
	)
	if filters.get("disposer"):
		q = q.where(d.disposer == filters.disposer)
	if filters.get("disposal_method"):
		q = q.where(d.disposal_method == filters.disposal_method)
	q = apply(
		q,
		filters,
		assignment=pa,
		company=d.company,
		employee=di.employee,
		date=d.disposal_date,
		item=di.item_code,
	)
	data = q.run(as_dict=True)
	for r in data:
		r.certificate = _("Yes") if r.disposal_certificate else _("Missing")

	columns = [
		link("ppe_disposal", "Disposal", "PPE Disposal", 150),
		col("disposal_date", "Date", "Date", 100),
		link("disposer", "Disposer", "Supplier", 150),
		col("disposal_method", "Method", width=120),
		link("item_code", "Item", "Item", 140),
		col("item_name", "Item Name", width=160),
		col("qty", "Qty", "Float", 70),
		link("employee", "Employee", "Employee", 110),
		col("employee_name", "Employee Name", width=150),
		link("department", "Department", "Department", 130),
		link("ppe_assignment", "Assignment", "PPE Assignment", 150),
		link("ppe_inspection", "Inspection", "PPE Inspection", 150),
		col("waste_transfer_note_no", "Waste Transfer Note", width=150),
		col("certificate", "Certificate", width=100),
		link("stock_entry", "Stock Entry", "Stock Entry", 150),
	]

	summary = [
		{"value": sum(flt(r.qty) for r in data), "label": _("Total Qty Disposed"), "datatype": "Float"}
	]
	for key, label in (("disposal_method", _("By {0}")), ("disposer", _("Via {0}"))):
		totals = {}
		for r in data:
			totals[r[key]] = totals.get(r[key], 0) + flt(r.qty)
		summary += [{"value": v, "label": label.format(k), "datatype": "Float"} for k, v in totals.items()]
	missing = len({r.ppe_disposal for r in data if not r.disposal_certificate})
	if missing:
		summary.append(
			{
				"value": missing,
				"label": _("Disposals Without Certificate"),
				"datatype": "Int",
				"indicator": "Red",
			}
		)
	return columns, data, None, None, summary
