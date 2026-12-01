# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""The PPE Audit Log as a report: who did what to which PPE, when, and through which document.

The log itself is stored by the app (append-only) and feeds the Activity panel on every PPE
document; this report is where people read and filter it.
"""

import frappe
from frappe import _
from frappe.query_builder.functions import Date
from frappe.utils import get_fullname

from upande_ppe.ppe_management.report.common import apply, category_bar, col, link, prepare

CATEGORIES = ("Holding", "Acknowledgement", "Charge", "Stock", "Approval", "Configuration")


def execute(filters=None):
	filters = prepare(filters)
	log = frappe.qb.DocType("PPE Audit Log")
	pa = frappe.qb.DocType("PPE Assignment")
	q = (
		frappe.qb.from_(log)
		.left_join(pa)
		.on(log.ppe_assignment == pa.name)
		.select(
			log.name.as_("log"),
			log.timestamp,
			log.user,
			log.event,
			log.category,
			log.employee,
			log.employee_name,
			log.item_code,
			log.qty,
			log.amount,
			log.from_status,
			log.to_status,
			log.reference_doctype,
			log.reference_name,
			log.ppe_assignment,
			log.remarks,
		)
		.orderby(log.timestamp, order=frappe.qb.desc)
		.orderby(log.name, order=frappe.qb.desc)
	)
	q = apply(q, filters, assignment=pa, company=log.company, employee=log.employee, date=Date(log.timestamp), item=log.item_code)
	for field in ("category", "user", "reference_doctype", "reference_name", "ppe_assignment"):
		if filters.get(field):
			q = q.where(log[field] == filters[field])
	if filters.get("event"):
		q = q.where(log.event.like(f"%{filters.event}%"))
	data = q.run(as_dict=True)

	names = {}
	for r in data:
		if r.user not in names:
			names[r.user] = get_fullname(r.user)
		# Moves made by the daily job carry no document
		r.user_name = _("System (daily check)") if not r.reference_name and r.user == "Administrator" else names[r.user]
		r.item_name = frappe.get_cached_value("Item", r.item_code, "item_name") if r.item_code else None
		# Document-level events (approvals, acknowledgements) have no quantity or amount
		r.qty = r.qty or None
		r.amount = r.amount or None

	columns = [
		col("timestamp", "When", "Datetime", 160),
		col("user_name", "By", width=140),
		col("event", "Event", width=220),
		col("category", "Category", width=110),
		link("employee", "Employee", "Employee", 120),
		col("employee_name", "Employee Name", width=150),
		link("item_code", "Item", "Item", 120),
		col("item_name", "Item Name", width=150),
		col("qty", "Qty", "Float", 70),
		col("amount", "Amount", "Currency", 110),
		col("from_status", "From", width=120),
		col("to_status", "To", width=120),
		link("reference_doctype", "Reference Type", "DocType", 130),
		col("reference_name", "Reference", "Dynamic Link", 160, options="reference_doctype"),
		link("ppe_assignment", "PPE Assignment", "PPE Assignment", 150),
		col("remarks", "Remarks", "Small Text", 220),
		link("log", "Log Entry", "PPE Audit Log", 90),
	]
	counts = [sum(1 for d in data if d.category == c) for c in CATEGORIES]
	# Same colours as the activity timeline on the documents
	chart = category_bar(
		[_(c) for c in CATEGORIES], counts, colors=["#2490ef", "#a46ded", "#00a7a0", "#29cd42", "#ecad4b", "#8d99a6"]
	)
	summary = [{"label": _("Events"), "value": len(data), "indicator": "Blue"}] + [
		{"label": _(c), "value": n, "indicator": "Gray"} for c, n in zip(CATEGORIES, counts, strict=True) if n
	]
	return columns, data, None, chart, summary
