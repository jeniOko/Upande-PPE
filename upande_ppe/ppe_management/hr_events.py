"""HR events: separations open a PPE Exit Clearance; transfers and promotions
draft an Additional Issue when the new kit differs from what the employee holds."""

import frappe
from frappe import _
from frappe.utils import cint, flt, get_link_to_form, nowdate

from upande_ppe.ppe_management.doctype.ppe_kit.ppe_kit import get_matching_kits
from upande_ppe.ppe_management.utils import (
	ACTIVE_HOLDING_STATUSES,
	get_employee_holdings,
	is_enabled,
	log_event,
	remaining_value,
)

LOCATION_BY_STATUS = {"In Cleaning": "Cleaning", "In Repair": "Repair"}


# ── exit clearance ───────────────────────────────────────────────────────────


def employee_on_update(doc, method=None):
	if not is_enabled("auto_create_exit_clearance"):
		return
	before = doc.get_doc_before_save()
	became_left = doc.status == "Left" and (not before or before.status != "Left")
	relieving_set = doc.relieving_date and (not before or str(before.relieving_date or "") != str(doc.relieving_date))
	if became_left or relieving_set:
		create_exit_clearance(doc.name)


def separation_after_insert(doc, method=None):
	if not is_enabled("auto_create_exit_clearance"):
		return
	create_exit_clearance(doc.employee, separation=doc.name)


def get_open_clearance(employee):
	return frappe.db.get_value(
		"PPE Exit Clearance",
		{"employee": employee, "docstatus": ["<", 2], "status": ["not in", ["Cleared", "Closed", "Cancelled"]]},
		"name",
	)


def create_exit_clearance(employee, separation=None):
	existing = get_open_clearance(employee)
	if existing:
		if separation and not frappe.db.get_value("PPE Exit Clearance", existing, "employee_separation"):
			frappe.db.set_value("PPE Exit Clearance", existing, "employee_separation", separation)
		return existing

	emp = frappe.db.get_value("Employee", employee, ["company", "relieving_date", "employee_name"], as_dict=True)
	doc = frappe.new_doc("PPE Exit Clearance")
	doc.employee = employee
	doc.company = emp.company
	doc.relieving_date = emp.relieving_date
	doc.employee_separation = separation
	for row in get_exit_rows(employee, emp.relieving_date):
		doc.append("items", row)
	doc.flags.ignore_permissions = True
	# Drafts for a person to finish; never block the action that raised them
	doc.flags.ignore_mandatory = True
	doc.insert()

	log_event(_("Exit clearance drafted"), "Holding", reference=doc, remarks=_("{0} holdings listed").format(len(doc.items)))
	from upande_ppe.ppe_management.tasks import notify, users_with_permission

	notify(
		users_with_permission("PPE Exit Clearance", "submit"),
		_("PPE exit clearance drafted for {0}").format(emp.employee_name),
		_("{0} lists {1} PPE items to collect.").format(get_link_to_form(doc.doctype, doc.name), len(doc.items)),
		doc.doctype,
		doc.name,
	)
	return doc.name


def get_exit_rows(employee, relieving_date=None):
	rows = []
	for h in get_employee_holdings(employee, ACTIVE_HOLDING_STATUSES):
		row = {
			"ppe_assignment": h.ppe_assignment,
			"ppe_assignment_item": h.ppe_assignment_item,
			"item_code": h.item_code,
			"item_name": h.item_name,
			"qty": h.qty,
			"issue_date": h.issue_date,
			"expiry_date": h.expiry_date,
			"issue_value": h.amount,
			"remaining_value": remaining_value(h.amount, h.issue_date, h.expiry_date, relieving_date),
			"current_location": LOCATION_BY_STATUS.get(h.holding_status, "Employee"),
			# OSHA s.6: never charged by default; HR ticks rows lost through the employee's fault
			"applicable_to_cost_recovery": 0,
		}
		rows.append(row)
	return rows


# ── transfers and promotions ─────────────────────────────────────────────────


def transfer_or_promotion_on_submit(doc, method=None):
	employee = frappe.get_doc("Employee", doc.employee)
	if employee.status != "Active":
		return
	kit, base = get_matching_kits(employee, employee.company)
	lines = {}
	for kit_name in (base, kit):
		if kit_name:
			for d in frappe.get_doc("PPE Kit", kit_name).items:
				lines[d.item_code] = d

	held = set()
	for h in get_employee_holdings(employee.name):
		held.add(h.item_code)
		variant_of = frappe.get_cached_value("Item", h.item_code, "variant_of")
		if variant_of:
			held.add(variant_of)
	missing = [d for code, d in lines.items() if code not in held]
	if not missing:
		return

	assignment = frappe.new_doc("PPE Assignment")
	assignment.employee = employee.name
	assignment.company = employee.company
	assignment.assignment_type = "Additional Issue"
	assignment.posting_date = nowdate()
	assignment.ppe_kit = kit or base
	assignment.source_doctype = doc.doctype
	assignment.source_name = doc.name
	assignment.remarks = _("Drafted after {0} {1}: the new kit has items the employee does not hold.").format(
		_(doc.doctype), doc.name
	)
	for d in missing:
		# A sized item stays the template; the size is picked on the draft
		template = d.item_code if cint(frappe.get_cached_value("Item", d.item_code, "has_variants")) else None
		item_code = d.item_code
		assignment.append(
			"items",
			{
				"item_code": item_code,
				"template_item": template,
				"qty": flt(d.qty),
				"entitled_qty": flt(d.qty),
				"requirement": d.requirement,
				"lifespan_years": d.lifespan_years,
			},
		)
	assignment.flags.ignore_permissions = True
	# Drafts for a person to finish; never block the action that raised them
	assignment.flags.ignore_mandatory = True
	assignment.insert()
	log_event(
		_("Additional issue drafted after {0}").format(_(doc.doctype)),
		"Holding",
		reference=assignment,
		remarks=", ".join(d.item_code for d in missing),
	)
