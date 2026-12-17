"""Install and migrate setup. Every step is idempotent and never overwrites a
client's own configuration (edited reasons, approvers, etc.)."""

import os

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from upande_ppe.ppe_management.utils import PPE_STOCK_ENTRY_TYPES
from upande_ppe.uninstall import register


DEFAULT_REASONS = [
	# reason, applicable to cost recovery, requires old item return
	("End of Life", 0, 1),
	("Wear and Tear", 0, 1),
	("Lost", 1, 0),
	("Stolen", 0, 0),
	("Damaged Through Negligence", 1, 1),
	("Manufacturer Defect", 0, 1),
	("Contaminated", 0, 1),
	("Wrong Size", 0, 1),
	("Role Change", 0, 1),
]


def after_install():
	"""First install: the structure the code needs, then starting content (email templates, print
	formats, replacement reasons, the deduction component) and the few settings a feature needs
	once it is switched on. After this, all of it belongs to the client: migrations never touch it."""
	if not ready():
		return
	setup_structure()
	create_salary_component()
	set_settings_defaults()
	set_default_reasons()
	create_email_templates()
	sync_print_formats()
	set_default_print_formats()


def after_migrate():
	"""Every migrate / deployment: only the structure the code depends on. Settings, email
	templates, print formats and reasons are never created, reset or overwritten here."""
	if not ready():
		return
	setup_structure()


def ready():
	# Setup needs ERPNext/HRMS DocTypes; on a site still being assembled it runs on the next migrate
	missing = {"erpnext", "hrms"} - set(frappe.get_installed_apps())
	if missing:
		print(f"PPE Management: setup deferred until {', '.join(sorted(missing))} is installed")
	return not missing


def setup_structure():
	setup_custom_fields()
	create_stock_entry_types()
	add_accounting_dimensions()
	sync_home_block()
	sync_app_icon()


def sync_app_icon():
	"""The desk home page's PPE icon shows the same logo as the apps screen: Upande's when
	upande_core is on the bench, else the PPE logo. Only the app's own logos are swapped, so a
	logo the client set on the icon stays."""
	from upande_ppe.branding import PPE_LOGO, UPANDE_LOGO, app_logo

	if not frappe.db.table_exists("Desktop Icon"):
		return
	logo = app_logo()
	for name in frappe.get_all(
		"Desktop Icon",
		filters={"app": "upande_ppe", "logo_url": ["in", [PPE_LOGO, UPANDE_LOGO]]},
		pluck="name",
	):
		if frappe.db.get_value("Desktop Icon", name, "logo_url") != logo:
			frappe.db.set_value("Desktop Icon", name, "logo_url", logo, update_modified=False)
	frappe.cache.delete_value("desktop_icons")  # per-user icon lists, rebuilt on next load


def get_custom_fields():
	ppe_line_fields = [
		{
			"fieldname": "ppe_section",
			"fieldtype": "Section Break",
			"label": "PPE",
			"insert_after": "employee_name",
			"collapsible": 1,
			"depends_on": "eval:doc.ppe_assignment || doc.ppe_document",
		},
		{
			"fieldname": "ppe_assignment",
			"fieldtype": "Link",
			"label": "PPE Assignment",
			"options": "PPE Assignment",
			"insert_after": "ppe_section",
			"read_only": 1,
			"search_index": 1,
		},
		{
			"fieldname": "ppe_assignment_item",
			"fieldtype": "Data",
			"label": "PPE Assignment Item",
			"insert_after": "ppe_assignment",
			"read_only": 1,
			"hidden": 1,
			"search_index": 1,
		},
		# The PPE document the line is for (PPE Repair, PPE Disposal, PPE Exit Clearance…); on
		# the line, not the header, so one request or entry can serve several PPE documents
		{
			"fieldname": "ppe_document_type",
			"fieldtype": "Link",
			"label": "PPE Document Type",
			"options": "DocType",
			"insert_after": "ppe_assignment_item",
			"read_only": 1,
			"hidden": 1,
		},
		{
			"fieldname": "ppe_document",
			"fieldtype": "Dynamic Link",
			"label": "PPE Document",
			"options": "ppe_document_type",
			"insert_after": "ppe_document_type",
			"read_only": 1,
			"search_index": 1,
		},
	]
	# The PPE document a purchase serves (a PPE Purchase Plan…), carried from the Material Request
	# through RFQ, Supplier Quotation, Purchase Order, Receipt and Invoice by ERPNext's mapping
	# (same fieldname), so the PPE document's Connections show each of them
	purchase_line_fields = [
		{
			"fieldname": "ppe_document_type",
			"fieldtype": "Link",
			"label": "PPE Document Type",
			"options": "DocType",
			"insert_after": "material_request_item",
			"read_only": 1,
			"hidden": 1,
		},
		{
			"fieldname": "ppe_document",
			"fieldtype": "Dynamic Link",
			"label": "PPE Document",
			"options": "ppe_document_type",
			"insert_after": "ppe_document_type",
			"read_only": 1,
			"depends_on": "ppe_document",
			"search_index": 1,
		},
	]
	purchase_lines = {
		dt: [dict(d) for d in purchase_line_fields]
		for dt in (
			"Request for Quotation Item",
			"Supplier Quotation Item",
			"Purchase Order Item",
			"Purchase Receipt Item",
			"Purchase Invoice Item",
		)
	}
	return {
		**purchase_lines,
		# PPE approvers, beside HRMS's leave / expense / shift approvers
		"Department": [
			{
				"fieldname": "ppe_approvers",
				"fieldtype": "Table",
				"label": "PPE Approver",
				"options": "Department Approver",
				"insert_after": "expense_approvers",
				"description": "The first approver in the list is the default PPE Approver.",
			},
		],
		"Employee": [
			{
				"fieldname": "ppe_approver",
				"fieldtype": "Link",
				"label": "PPE Approver",
				"options": "User",
				"insert_after": "shift_request_approver",
				"ignore_user_permissions": 1,
			},
		],
		"Material Request Item": [dict(d) for d in ppe_line_fields],
		"Stock Entry Detail": [dict(d) for d in ppe_line_fields]
		+ [
			{
				"fieldname": "ppe_inspection",
				"fieldtype": "Link",
				"label": "PPE Inspection",
				"options": "PPE Inspection",
				"insert_after": "ppe_document",
				"read_only": 1,
			},
			# Free text, not ERPNext serials: stock stays unserialized, the PPE app follows each unit
			{
				"fieldname": "ppe_serial_nos",
				"fieldtype": "Small Text",
				"label": "PPE Serial Nos",
				"insert_after": "ppe_inspection",
				"depends_on": "eval:doc.ppe_assignment_item && ['PPE Issue', 'PPE Return', 'PPE Disposal Collection'].includes(parent.stock_entry_type)",
				"read_only_depends_on": "eval:parent.docstatus > 0",
				"description": "Optional, one per line. On an issue: the numbers on the units handed over. On a return or collection: which units came back, when only some did",
				"no_copy": 1,
			},
		],
	}


def setup_custom_fields():
	fields = get_custom_fields()
	for rows in fields.values():
		for df in rows:
			df.setdefault("module", "PPE Management")
	create_custom_fields(fields, update=True)


def create_stock_entry_types():
	for name, purpose in PPE_STOCK_ENTRY_TYPES.items():
		if not frappe.db.exists("Stock Entry Type", name):
			frappe.get_doc({"doctype": "Stock Entry Type", "name": name, "purpose": purpose}).insert(
				ignore_permissions=True
			)
			register("Stock Entry Type", name)


def create_salary_component():
	if not frappe.db.exists("DocType", "Salary Component"):
		return
	if not frappe.db.exists("Salary Component", "PPE Deduction"):
		frappe.get_doc(
			{
				"doctype": "Salary Component",
				"salary_component": "PPE Deduction",
				"salary_component_abbr": "PPED",
				"type": "Deduction",
				"description": "Recovery of PPE lost or damaged through the employee's own fault, after show-cause and signed consent",
				"depends_on_payment_days": 0,
			}
		).insert(ignore_permissions=True)
		register("Salary Component", "PPE Deduction")


def set_default_reasons():
	settings = frappe.get_single("PPE Settings")
	if settings.replacement_reasons:
		return
	for reason, chargeable, needs_return in DEFAULT_REASONS:
		settings.append(
			"replacement_reasons",
			{
				"reason": reason,
				"applicable_to_cost_recovery": chargeable,
				"requires_old_item_return": needs_return,
				"requires_attachment": 1 if reason == "Stolen" else 0,
			},
		)
	settings.flags.ignore_mandatory = True
	settings.save(ignore_permissions=True)


def set_settings_defaults():
	settings = frappe.get_single("PPE Settings")
	changed = False
	if not settings.charge_approver_role:
		settings.charge_approver_role = "HR Manager"
		changed = True
	if not settings.ppe_deduction_salary_component and frappe.db.exists("Salary Component", "PPE Deduction"):
		settings.ppe_deduction_salary_component = "PPE Deduction"
		changed = True
	if changed:
		settings.flags.ignore_mandatory = True
		settings.save(ignore_permissions=True)


# ── workspace home block ─────────────────────────────────────────────────────

HOME_BLOCK = "PPE Home"


def sync_home_block():
	"""The PPE workspace's live home block. Its source lives in ppe_management/home_block/."""
	folder = os.path.join(os.path.dirname(__file__), "ppe_management", "home_block")

	def read(name):
		with open(os.path.join(folder, name)) as f:
			return f.read()

	values = {"html": read("home.html"), "style": read("home.css"), "script": read("home.js"), "private": 0}
	if frappe.db.exists("Custom HTML Block", HOME_BLOCK):
		doc = frappe.get_doc("Custom HTML Block", HOME_BLOCK)
		if any(doc.get(k) != v for k, v in values.items()):
			doc.update(values)
			doc.save(ignore_permissions=True)
	else:
		frappe.get_doc({"doctype": "Custom HTML Block", **values}).insert(
			set_name=HOME_BLOCK, ignore_permissions=True
		)
	register("Custom HTML Block", HOME_BLOCK)


# ── Follow via Email templates ───────────────────────────────────────────────

EMAIL_TEMPLATES = {
	"PPE Approval Notification": (
		"ppe_approval_notification_template",
		"PPE request {{ name }} for {{ employee_name }} needs your approval",
		"ppe_approval.html",
	),
	"PPE Status Notification": (
		"ppe_status_notification_template",
		"PPE request {{ name }} for {{ employee_name }} was {{ approval_status|lower }}",
		"ppe_status.html",
	),
	"PPE Approver Change Notification": (
		"ppe_approver_change_notification_template",
		"PPE request {{ name }} for {{ employee_name }} has a new approver",
		"ppe_approver_change.html",
	),
}


# name, DocType, template in templates/print (the starting design only)
PRINT_FORMATS = [
	("PPE Issue Acknowledgement", "PPE Assignment", "acknowledgement"),
	("PPE Show-Cause Letter", "PPE Assignment", "show_cause"),
	("PPE Repair Show-Cause Letter", "PPE Repair", "show_cause"),
	("PPE Exit Show-Cause Letter", "PPE Exit Clearance", "show_cause"),
	("PPE Cost Recovery Consent Form", "PPE Assignment", "consent"),
	("PPE Repair Cost Recovery Consent Form", "PPE Repair", "consent"),
	("PPE Exit Cost Recovery Consent Form", "PPE Exit Clearance", "consent"),
	("PPE Card", "Employee", "ppe_card"),
	("PPE Clearance Form", "PPE Exit Clearance", "clearance"),
]
TEMPLATE_DIR = os.path.join(os.path.dirname(__file__), "templates", "print")
INCLUDE = '{% include "upande_ppe/templates/print/'


def print_format_html(template):
	"""The template with its partials written in, so the whole form is editable in Print Format."""
	with open(os.path.join(TEMPLATE_DIR, f"{template}.html")) as fp:
		html = fp.read()
	while INCLUDE in html:
		start = html.index(INCLUDE)
		end = html.index("%}", start) + 2
		partial = html[start + len(INCLUDE) : html.index('"', start + len(INCLUDE))].removesuffix(".html")
		html = html[:start] + print_format_html(partial).strip() + html[end:]
	return html


def sync_print_formats():
	"""Ordinary (non-standard) Jinja Print Formats: editable in the Print Format form and printed
	from the ERPNext print view with any letterhead. Created when missing; never overwritten,
	so a client's edits stay. Delete one and migrate to get the original back."""
	for name, doctype, template in PRINT_FORMATS:
		if frappe.db.exists("Print Format", name):
			continue
		html = print_format_html(template)
		frappe.get_doc(
			{
				"doctype": "Print Format",
				"name": name,
				"doc_type": doctype,
				"module": "PPE Management",
				"standard": "No",
				"custom_format": 1,
				"print_format_type": "Jinja",
				"print_format_for": "DocType",
				"html": html,
				"font_size": 11,
				"margin_top": 12,
				"margin_bottom": 12,
				"margin_left": 14,
				"margin_right": 14,
				"page_number": "Hide",
				"default_print_language": "en",
			}
		).insert(ignore_permissions=True)


def add_accounting_dimensions():
	"""Dimensions created before this app was installed; ERPNext adds later ones itself."""
	from erpnext.accounts.doctype.accounting_dimension.accounting_dimension import (
		create_accounting_dimensions_for_doctype,
	)

	for doctype in frappe.get_hooks("accounting_dimension_doctypes", app_name="upande_ppe"):
		create_accounting_dimensions_for_doctype(doctype)


# What ERPNext's Print button uses for these documents, unless the client picked another
DEFAULT_PRINT_FORMATS = {
	"PPE Assignment": "PPE Issue Acknowledgement",
	"PPE Exit Clearance": "PPE Clearance Form",
}


def set_default_print_formats():
	from frappe.custom.doctype.property_setter.property_setter import make_property_setter

	for doctype, print_format in DEFAULT_PRINT_FORMATS.items():
		if frappe.get_meta(doctype).default_print_format or not frappe.db.exists("Print Format", print_format):
			continue
		make_property_setter(
			doctype, None, "default_print_format", print_format, "Data", for_doctype=True, validate_fields_for_doctype=False
		)


def create_email_templates():
	"""Created once; after that they are the client's to edit."""
	folder = os.path.join(os.path.dirname(__file__), "templates", "emails")
	settings = frappe.get_single("PPE Settings")
	changed = False
	for name, (setting, subject, filename) in EMAIL_TEMPLATES.items():
		if not frappe.db.exists("Email Template", name):
			with open(os.path.join(folder, filename)) as f:
				html = f.read()
			frappe.get_doc(
				{
					"doctype": "Email Template",
					"subject": subject,
					"use_html": 1,
					"response_html": html,
					"reference_doctype": "PPE Assignment",
				}
			).insert(set_name=name, ignore_permissions=True)
			register("Email Template", name)
		if not settings.get(setting):
			settings.set(setting, name)
			changed = True
	if changed:
		settings.flags.ignore_mandatory = True
		settings.save(ignore_permissions=True)
