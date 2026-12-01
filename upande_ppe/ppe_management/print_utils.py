"""Jinja helpers for the PPE print formats (registered in hooks.jinja)."""

import io

import frappe
from frappe import _
from frappe.utils import add_months, cint, flt, format_date, getdate

from upande_ppe.ppe_management.utils import (
	ACTIVE_HOLDING_STATUSES,
	get_employee_holdings,
	get_holding,
	get_settings,
	remaining_value,
)


def qr_svg(text, scale=3):
	"""Inline SVG QR code, so scanned paper copies can be matched to their record."""
	import pyqrcode

	buffer = io.BytesIO()
	pyqrcode.create(str(text)).svg(buffer, scale=cint(scale) or 3, xmldecl=False, svgns=True)
	return buffer.getvalue().decode()


def get_ppe_card_items(employee):
	rows = get_employee_holdings(employee, ACTIVE_HOLDING_STATUSES)
	planned = {r.next_inspection for r in rows if r.next_inspection}
	next_due = {}
	if planned:
		next_due = dict(
			frappe.get_all(
				"PPE Inspection",
				filters={"name": ["in", list(planned)], "docstatus": 0},
				fields=["name", "scheduled_date"],
				as_list=True,
			)
		)
	for r in rows:
		r.size = get_size_label(r.item_code)
		r.next_inspection = next_due.get(r.next_inspection)
	return rows


def get_size_label(item_code):
	"""Attribute values of a variant, e.g. "42" or "XL"; blank for plain items."""
	if not item_code or not frappe.get_cached_value("Item", item_code, "variant_of"):
		return ""
	values = frappe.get_all(
		"Item Variant Attribute",
		filters={"parent": item_code, "parenttype": "Item"},
		pluck="attribute_value",
		order_by="idx",
	)
	return " / ".join(v for v in values if v)


def get_charge_lines(doc):
	"""What the charge covers, line by line, for the show-cause letter and consent form."""
	basis = get_settings().charge_basis
	lines = []
	if doc.doctype == "PPE Assignment":
		for d in doc.items:
			if not cint(d.applicable_to_cost_recovery) or not d.replaces:
				continue
			old = get_holding(d.replaces)
			issue_value = flt(old.amount) / flt(old.issued_qty or 1) * flt(d.qty) if old.issued_qty else 0
			charged = (
				remaining_value(issue_value, old.issue_date, old.expiry_date, doc.posting_date)
				if basis == "Remaining Life Value"
				else issue_value
			)
			lines.append(
				frappe._dict(
					item_name=old.item_name,
					qty=flt(d.qty),
					reason=d.replacement_reason,
					issue_date=old.issue_date,
					issue_value=flt(issue_value, 2),
					charged_value=flt(charged, 2),
				)
			)
	elif doc.doctype == "PPE Repair":
		for d in doc.items:
			if cint(d.applicable_to_cost_recovery) and d.repair_outcome == "Repaired":
				lines.append(
					frappe._dict(
						item_name=d.item_name,
						qty=flt(d.qty),
						reason=d.reason,
						issue_date=None,
						issue_value=flt(d.line_cost),
						charged_value=flt(d.line_cost),
						detail=d.fault_description,
					)
				)
	elif doc.doctype == "PPE Exit Clearance":
		for d in doc.items:
			if cint(d.applicable_to_cost_recovery) and d.return_outcome == "Not Returned":
				lines.append(
					frappe._dict(
						item_name=d.item_name,
						qty=flt(d.qty),
						reason=_("Not returned on exit"),
						issue_date=d.issue_date,
						issue_value=flt(d.issue_value),
						charged_value=flt(
							d.remaining_value if basis == "Remaining Life Value" else d.issue_value
						),
					)
				)
	return lines


def get_installment_schedule(doc):
	amount = flt(doc.get("approved_amount"), 2)
	if doc.get("recovery_method") != "Payroll Deduction":
		label = _("Final dues") if doc.get("recovery_method") == "Final Dues" else _("On payment")
		return [frappe._dict(month=label, amount=amount)]

	installments = cint(doc.get("installments")) or 1
	first = getdate(doc.get("first_payroll_date") or frappe.utils.nowdate())
	each = flt(amount / installments, 2)
	schedule = []
	for i in range(installments):
		value = each if i < installments - 1 else flt(amount - each * (installments - 1), 2)
		schedule.append(frappe._dict(month=format_date(add_months(first, i), "MMMM yyyy"), amount=value))
	return schedule
