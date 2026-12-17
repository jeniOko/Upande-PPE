app_name = "upande_ppe"
app_title = "PPE Management"
app_publisher = "Jeniffer"
app_description = "An app that facilitates the entire lifecycle of personal protective equipment within an organization. This app helps in compliance to the law."
app_email = "okothjeniffer06@gmail.com"
app_license = "mit"

# Apps
# ------------------

required_apps = ["erpnext", "hrms", "upande_stores"]


from upande_ppe.branding import app_logo

add_to_apps_screen = [
	{
		"name": "upande_ppe",
		"logo": app_logo(),
		"title": "PPE",
		"route": "/desk/ppe",
	}
]

# Includes in <head>
# ------------------

app_include_js = "ppe.bundle.js"
app_include_css = "ppe.bundle.css"

doctype_js = {
	"Employee": "public/js/employee.js",
	"Stock Entry": "public/js/stock_entry.js",
	"Material Request": "public/js/material_request.js",
}

calendars = ["PPE Inspection", "PPE Cleaning Roster"]

# Jinja
# ----------

jinja = {
	"methods": [
		"upande_ppe.ppe_management.print_utils.qr_svg",
		"upande_ppe.ppe_management.print_utils.get_ppe_card_items",
		"upande_ppe.ppe_management.print_utils.get_charge_lines",
		"upande_ppe.ppe_management.print_utils.get_installment_schedule",
	],
}

# Installation
# ------------

after_install = "upande_ppe.install.after_install"
after_migrate = "upande_ppe.install.after_migrate"
before_uninstall = "upande_ppe.uninstall.before_uninstall"
after_uninstall = "upande_ppe.uninstall.after_uninstall"

# Session
# -------

boot_session = "upande_ppe.ppe_management.utils.boot_session"

# Dashboards
# ----------

override_doctype_dashboards = {
	"Employee": "upande_ppe.ppe_management.dashboard.employee_dashboard",
}

# Document Events
# ---------------

doc_events = {
	"Stock Entry": {
		"before_validate": "upande_ppe.ppe_management.stock.stock_entry_before_validate",
		"validate": "upande_ppe.ppe_management.stock.stock_entry_validate",
		"before_submit": "upande_ppe.ppe_management.stock.stock_entry_before_submit",
		"on_submit": "upande_ppe.ppe_management.stock.stock_entry_on_submit",
		"before_cancel": "upande_ppe.ppe_management.stock.stock_entry_before_cancel",
		"on_cancel": "upande_ppe.ppe_management.stock.stock_entry_on_cancel",
	},
	"Material Request": {
		"validate": "upande_ppe.ppe_management.stock.material_request_validate",
		"after_insert": "upande_ppe.ppe_management.doctype.ppe_purchase_plan.ppe_purchase_plan.material_request_saved",
		"on_submit": "upande_ppe.ppe_management.doctype.ppe_purchase_plan.ppe_purchase_plan.material_request_changed",
		"on_cancel": "upande_ppe.ppe_management.doctype.ppe_purchase_plan.ppe_purchase_plan.material_request_gone",
		"on_trash": "upande_ppe.ppe_management.doctype.ppe_purchase_plan.ppe_purchase_plan.material_request_gone",
	},
	"Payment Entry": {
		"on_submit": "upande_ppe.ppe_management.charges.payment_entry_changed",
		"on_cancel": "upande_ppe.ppe_management.charges.payment_entry_changed",
	},
	"Salary Slip": {
		"on_submit": "upande_ppe.ppe_management.charges.salary_slip_changed",
		"on_cancel": "upande_ppe.ppe_management.charges.salary_slip_changed",
	},
	"Additional Salary": {
		"on_cancel": "upande_ppe.ppe_management.charges.additional_salary_on_cancel",
	},
	"Full and Final Statement": {
		"before_insert": "upande_ppe.ppe_management.charges.full_and_final_before_insert",
		"after_insert": "upande_ppe.ppe_management.charges.full_and_final_after_insert",
		"on_submit": "upande_ppe.ppe_management.charges.full_and_final_changed",
		"on_cancel": "upande_ppe.ppe_management.charges.full_and_final_changed",
	},
	"Employee": {
		"on_update": "upande_ppe.ppe_management.hr_events.employee_on_update",
	},
	"Employee Separation": {
		"after_insert": "upande_ppe.ppe_management.hr_events.separation_after_insert",
	},
	"Employee Transfer": {
		"on_submit": "upande_ppe.ppe_management.hr_events.transfer_or_promotion_on_submit",
	},
	"Employee Promotion": {
		"on_submit": "upande_ppe.ppe_management.hr_events.transfer_or_promotion_on_submit",
	},
	"Item Group": {
		"on_update": "upande_ppe.ppe_management.utils.clear_ppe_cache",
		"after_rename": "upande_ppe.ppe_management.utils.clear_ppe_cache",
		"on_trash": "upande_ppe.ppe_management.utils.clear_ppe_cache",
	},
	# Signed forms and other evidence on submitted PPE documents cannot be deleted
	"File": {"on_trash": "upande_ppe.ppe_management.utils.protect_evidence"},
	# A disposal service bought through procurement brings its supplier and cost back to the disposal;
	# orders and receipts move PPE Purchase Plans along (Ordered, Received)
	"Purchase Order": {
		"on_submit": ["upande_ppe.ppe_management.doctype.ppe_disposal.ppe_disposal.follow_purchase", "upande_ppe.ppe_management.doctype.ppe_purchase_plan.ppe_purchase_plan.follow_purchase"],
		"on_cancel": ["upande_ppe.ppe_management.doctype.ppe_disposal.ppe_disposal.follow_purchase", "upande_ppe.ppe_management.doctype.ppe_purchase_plan.ppe_purchase_plan.follow_purchase"],
	},
	"Purchase Receipt": {
		"on_submit": "upande_ppe.ppe_management.doctype.ppe_purchase_plan.ppe_purchase_plan.follow_purchase",
		"on_cancel": "upande_ppe.ppe_management.doctype.ppe_purchase_plan.ppe_purchase_plan.follow_purchase",
	},
	"Purchase Invoice": {
		"on_submit": ["upande_ppe.ppe_management.doctype.ppe_disposal.ppe_disposal.follow_purchase", "upande_ppe.ppe_management.doctype.ppe_purchase_plan.ppe_purchase_plan.follow_purchase"],
		"on_cancel": ["upande_ppe.ppe_management.doctype.ppe_disposal.ppe_disposal.follow_purchase", "upande_ppe.ppe_management.doctype.ppe_purchase_plan.ppe_purchase_plan.follow_purchase"],
	},
}

# Serial numbers: lines that name which units they handle are checked against the holding
for _ppe_doctype in ("PPE Cleaning", "PPE Repair", "PPE Disposal", "PPE Inspection"):
	doc_events.setdefault(_ppe_doctype, {})["validate"] = "upande_ppe.ppe_management.serials.validate_unit_picks"
doc_events["PPE Inspection"]["on_submit"] = "upande_ppe.ppe_management.serials.log_inspection"
doc_events["PPE Exit Clearance"] = {
	"validate": "upande_ppe.ppe_management.serials.exit_lines",
	"before_update_after_submit": "upande_ppe.ppe_management.serials.exit_lines",
}

# Scheduled Tasks
# ---------------

scheduler_events = {
	"daily": [
		"upande_ppe.ppe_management.tasks.daily",
	],
}

# Permissions
# -----------

has_permission = {
	"PPE Audit Log": "upande_ppe.ppe_management.doctype.ppe_audit_log.ppe_audit_log.has_permission",
}

# The audit log stays when the documents it describes are deleted
ignore_links_on_delete = ["PPE Audit Log", "PPE Serial No", "PPE Serial No Event"]

# Deleting a PPE document first drops the references other documents keep to it (so documents
# that point at each other can both be deleted once cancelled)
for _ppe_doctype in (
	"PPE Assignment",
	"Bulk PPE Assignment",
	"PPE Inspection",
	"PPE Cleaning",
	"PPE Repair",
	"PPE Disposal",
	"PPE Exit Clearance",
):
	_events = doc_events.setdefault(_ppe_doctype, {})
	_events["on_trash"] = [
		*([_events["on_trash"]] if isinstance(_events.get("on_trash"), str) else _events.get("on_trash", [])),
		"upande_ppe.ppe_management.utils.release_links_on_delete",
	]

# Each transaction can have its own reference so the cancel link check ignores the log
auto_cancel_exempted_doctypes = ["PPE Audit Log"]

# ERPNext adds every Accounting Dimension to these, as on its own transactions
accounting_dimension_doctypes = ["PPE Assignment", "Bulk PPE Assignment", "PPE Repair"]

export_python_type_annotations = True
