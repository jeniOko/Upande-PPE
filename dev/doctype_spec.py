"""Single source for every PPE DocType definition.

Run `python dev/doctype_spec.py` from the app root to (re)write the DocType JSON
files. Controllers and form scripts are only stubbed when missing, so hand-written
code is never overwritten. After running it, `bench --site <site> migrate`.
"""

import json
import os
import re

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULE = "PPE Management"
MODULE_DIR = os.path.join(APP_ROOT, "upande_ppe", "ppe_management", "doctype")
TIMESTAMP = "2026-10-29 12:00:00.000000"

ALL_DOCTYPES = []


# ── field helpers ────────────────────────────────────────────────────────────


def f(fieldname, fieldtype="Data", label=None, options=None, **kw):
	df = {"fieldname": fieldname, "fieldtype": fieldtype}
	if label is None and fieldtype not in ("Column Break", "Section Break"):
		label = fieldname.replace("_", " ").title()
	if label:
		df["label"] = label
	if options:
		df["options"] = options
	for k, v in kw.items():
		if v is None:
			continue
		if v is True:
			v = 1
		elif v is False:
			v = 0
		df[k] = v
	return df


def tab(fieldname, label, **kw):
	return f(fieldname, "Tab Break", label, **kw)


def sec(fieldname, label=None, **kw):
	return f(fieldname, "Section Break", label, **kw)


def col(fieldname):
	return f(fieldname, "Column Break")


def ro(fieldname, fieldtype="Data", label=None, options=None, **kw):
	return f(fieldname, fieldtype, label, options, read_only=1, **kw)


def link(fieldname, doctype, label=None, **kw):
	return f(fieldname, "Link", label, doctype, **kw)


def fetched(fieldname, source, fieldtype="Data", label=None, options=None, **kw):
	return f(fieldname, fieldtype, label, options, fetch_from=source, read_only=1, **kw)


def money(fieldname, label=None, **kw):
	kw.setdefault("options", "currency")
	return f(fieldname, "Currency", label, **kw)


def select(fieldname, options, label=None, **kw):
	return f(fieldname, "Select", label, "\n".join(options), **kw)


def naming_series(prefix):
	return f(
		"naming_series",
		"Select",
		"Series",
		prefix,
		default=prefix,
		reqd=1,
		no_copy=1,
		print_hide=1,
		set_only_once=1,
	)


def amended_from(doctype):
	return link("amended_from", doctype, "Amended From", read_only=1, no_copy=1, print_hide=1, search_index=1)


def currency_fields():
	return [link("currency", "Currency", read_only=1, hidden=1, fetch_from="company.default_currency")]


# ── permission helpers ───────────────────────────────────────────────────────

FULL = dict(read=1, write=1, create=1, delete=1, report=1, export=1, print=1, email=1, share=1)
READ = dict(read=1, report=1, export=1, print=1, email=1)


def perm(role, level="full", submittable=False, **extra):
	p = dict(FULL) if level == "full" else dict(READ)
	if level == "write":
		p.update(write=1, create=1)
	if submittable and level in ("full", "submit"):
		p.update(submit=1, cancel=1, amend=1)
	if level == "submit":
		p.update(write=1, create=1, submit=1)
	p.update(extra)
	p["role"] = role
	return p


# ── doctype builder ──────────────────────────────────────────────────────────


def doctype(name, fields, **kw):
	ALL_DOCTYPES.append((name, fields, kw))


def snake(name):
	return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def class_name(name):
	# Frappe's rule: the DocType name without spaces ("PPE Item Group" -> PPEItemGroup)
	return name.replace(" ", "").replace("-", "_")


# Descriptions that change what the user decides stay on the form; the rest sit behind
# the info icon next to the label (Show Description on Click), so forms stay short.
VISIBLE_DESCRIPTIONS = {
	("PPE Assignment", "approver_remarks"),
	("PPE Assignment Item", "applicable_to_cost_recovery"),
	("PPE Inspection", "inspection_type"),
	("PPE Repair", "purchase_invoice"),
	("PPE Disposal", "disposer"),
	("PPE Settings", "enable_ppe_charges"),
	("PPE Settings", "material_request_action"),
	("PPE Settings", "purchase_request_action"),
	("PPE Settings", "warehouse_per_item_row"),
	("PPE Settings", "restrict_ppe_items_to_ppe_route"),
}
# Layout and table fields keep their notes inline (the info icon is for input fields)
INLINE_DESCRIPTION_TYPES = {"Section Break", "Tab Break", "Column Break", "Table", "Table MultiSelect", "HTML", "Button"}


def build(name, fields, kw):
	istable = kw.pop("istable", 0)
	for df in fields:
		if (
			df.get("description")
			and df["fieldtype"] not in INLINE_DESCRIPTION_TYPES
			and (name, df["fieldname"]) not in VISIBLE_DESCRIPTIONS
		):
			df["show_description_on_click"] = 1
	d = {
		"actions": [],
		"allow_rename": 0,
		"creation": TIMESTAMP,
		"doctype": "DocType",
		"engine": "InnoDB",
		"field_order": [df["fieldname"] for df in fields],
		"fields": fields,
		"index_web_pages_for_search": 0,
		"links": kw.pop("links", []),
		"modified": TIMESTAMP,
		"modified_by": "Administrator",
		"module": MODULE,
		"name": name,
		"owner": "Administrator",
		"permissions": [] if istable else kw.pop("permissions"),
		"row_format": "Dynamic",
		"sort_field": kw.pop("sort_field", "creation"),
		"sort_order": "DESC",
		"states": [],
	}
	if istable:
		d.update(istable=1, editable_grid=1)
	else:
		d["track_changes"] = kw.pop("track_changes", 1)
	d.update(kw)
	return d


def keep_or_bump_modified(path, data):
	"""Frappe only re-imports a file whose `modified` is newer than the database copy.

	Keep the old stamp when nothing else changed (no noise in git); otherwise stamp now,
	so `bench migrate` picks the change up on sites that already have the record.
	"""
	from datetime import datetime

	if os.path.exists(path):
		with open(path) as fp:
			old = json.load(fp)
		strip = lambda d: {k: v for k, v in d.items() if k != "modified"}  # noqa: E731
		if strip(old) == strip(data):
			data["modified"] = old.get("modified", data.get("modified"))
			return
	data["modified"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")


def write_files(name, d):
	folder = os.path.join(MODULE_DIR, snake(name))
	os.makedirs(folder, exist_ok=True)
	keep_or_bump_modified(os.path.join(folder, f"{snake(name)}.json"), d)
	with open(os.path.join(folder, f"{snake(name)}.json"), "w") as fp:
		json.dump(d, fp, indent=1, sort_keys=True, ensure_ascii=False)
		fp.write("\n")

	init = os.path.join(folder, "__init__.py")
	if not os.path.exists(init):
		open(init, "w").close()

	controller = os.path.join(folder, f"{snake(name)}.py")
	if not os.path.exists(controller):
		with open(controller, "w") as fp:
			fp.write(
				"# Copyright (c) 2026, Upande and contributors\n# For license information, please see license.txt\n\n"
				"from frappe.model.document import Document\n\n\n"
				f"class {class_name(name)}(Document):\n\tpass\n"
			)


# ════════════════════════════════════════════════════════════════════════════
# Child tables
# ════════════════════════════════════════════════════════════════════════════

doctype("PPE Item Group", [link("item_group", "Item Group", reqd=1, in_list_view=1)], istable=1)

doctype(
	"PPE Disposal Warehouse",
	[link("warehouse", "Warehouse", reqd=1, in_list_view=1)],
	istable=1,
)

doctype(
	"PPE Replacement Reason",
	[
		f("reason", "Data", reqd=1, in_list_view=1, columns=3),
		f("applicable_to_cost_recovery", "Check", in_list_view=1, columns=2),
		f("requires_old_item_return", "Check", in_list_view=1, columns=2),
		f("requires_attachment", "Check", in_list_view=1, columns=2),
		f("disabled", "Check", in_list_view=1, columns=1),
		f(
			"description",
			"Small Text",
			description="Guidance shown to supervisors when they pick this reason",
		),
	],
	istable=1,
)

doctype(
	"PPE Company Default",
	[
		link("company", "Company", reqd=1, in_list_view=1, columns=2),
		link(
			"issue_warehouse",
			"Warehouse",
			"Default Issue Warehouse",
			in_list_view=1,
			columns=2,
			description="Optional. Leave blank where the company issues from several stores; each assignment then picks its own.",
		),
		link(
			"disposal_warehouse",
			"Warehouse",
			in_list_view=1,
			columns=2,
			description="Quantity only; items arrive here at zero value",
		),
		link("default_cost_center", "Cost Center", description="Used when neither the employee nor their department has a Payroll Cost Center"),
		col("cb_accounts"),
		link("ppe_expense_account", "Account", "PPE Expense Account", in_list_view=1, columns=2),
		link("employee_recovery_receivable_account", "Account", "Employee Recovery Receivable Account"),
		link("ppe_recovery_account", "Account", "PPE Recovery Account"),
		link(
			"ppe_policy",
			"Terms and Conditions",
			"PPE Policy",
			in_list_view=1,
			columns=2,
			description="Publish a new version as a new record; each assignment keeps the version that was acknowledged",
		),
		f(
			"planning_months",
			"Int",
			"Purchase Planning Months",
			non_negative=1,
			description="How far ahead a new PPE Purchase Plan looks: it sets Plan Up To that many months from the Posting Date. Blank: 3 months.",
		),
	],
	istable=1,
)

doctype(
	"PPE Kit Item",
	[
		link("item_code", "Item", reqd=1, in_list_view=1, columns=2),
		fetched("item_name", "item_code.item_name", in_list_view=1, columns=2),
		f("disposable", "Check", description="Worn once and not returned (e.g. dust masks, gloves): issued as Consumed, never collected back"),
		link(
			"alternative_item",
			"Item",
			"Alternative Item",
			in_list_view=1,
			columns=2,
			description="May be issued instead of this item (e.g. another brand) and counts as it; a sized item covers all its sizes",
		),
		fetched("item_group", "item_code.item_group", "Link", options="Item Group"),
		fetched("has_variants", "item_code.has_variants", "Check", "Sized (Template)"),
		col("cb1"),
		f("qty", "Float", "Qty", reqd=1, default="1", in_list_view=1, columns=1),
		fetched("uom", "item_code.stock_uom", "Link", "UOM", "UOM", in_list_view=1, columns=1),
		select("requirement", ["Mandatory", "Optional"], reqd=1, default="Mandatory", in_list_view=1, columns=1),
		f(
			"lifespan_years",
			"Float",
			"Lifespan (Years)",
			in_list_view=1,
			columns=1,
			precision="2",
			description="In years; decimals allowed (0.25 = 3 months, 0.5 = 6 months). Sets the expiry date and how far ahead inspections are scheduled. Leave 0 for no expiry.",
		),
	],
	istable=1,
)

doctype(
	"PPE Inspection Template Item",
	[
		f("checkpoint", "Data", reqd=1, in_list_view=1, columns=6, description="What to check, e.g. Sole – no cracks or separation"),
		f("critical", "Check", "Mandatory", in_list_view=1, columns=1, description="Must pass: a Damaged result on this point makes the item unfit"),
		f("guidance", "Small Text", in_list_view=1, columns=3),
	],
	istable=1,
)

ASSIGNMENT_HOLDING_STATUSES = [
	"",
	"In Use",
	"In Cleaning",
	"In Repair",
	"Due for Replacement",
	"Expired",
	"Replaced",
	"Lost",
	"Returned",
	"Returned to Stock",
	"Written Off",
	"Disposed",
	"Consumed",
]

doctype(
	"PPE Assignment Item",
	[
		link("item_code", "Item", reqd=1, in_list_view=1, columns=2),
		fetched("item_name", "item_code.item_name", in_list_view=1, columns=2),
		f(
			"size",
			"Data",
			"Size",
			in_list_view=1,
			columns=1,
			allow_on_submit=1,
			read_only_depends_on="eval:doc.variant_of || doc.template_item || parent.docstatus > 0",
			description="Sized items (variants): set from the item; use Choose Sizes to pick it. Other items: type the size if it matters, e.g. 42 or XL",
		),
		fetched("variant_of", "item_code.variant_of", "Link", options="Item", hidden=1),
		fetched("item_group", "item_code.item_group", "Link", options="Item Group"),
		link("template_item", "Item", "Kit Item (Template)", read_only=1, description="The sized item this line is one size of"),
		link("alternative_for", "Item", "Alternative For", read_only=1, allow_on_submit=1, description="The kit item this line is issued instead of"),
		f(
			"disposable",
			"Check",
			read_only_depends_on="eval:parent.docstatus > 0",
			description="Worn once and not returned: issued as Consumed, never collected back, no inspections",
		),
		fetched("uom", "item_code.stock_uom", "Link", "UOM", options="UOM"),
		link(
			"warehouse",
			"Warehouse",
			in_list_view=1,
			columns=2,
			description="Where this item is issued from. Defaults to the Issue Warehouse; returns to store go back here.",
		),
		select("requirement", ["Optional", "Mandatory"], default="Optional", read_only=1),
		col("cb_qty"),
		f("qty", "Float", "Qty", reqd=1, default="1", in_list_view=1, columns=1),
		f("entitled_qty", "Float", "Entitled Qty", read_only=1, description="From the matched kit"),
		ro("actual_qty", "Float", "Available Qty", no_copy=1, description="In this line's warehouse, when last saved"),
		ro("issued_qty", "Float", "Issued Qty", no_copy=1, allow_on_submit=1),
		ro("returned_qty", "Float", "Returned Qty", no_copy=1, allow_on_submit=1, depends_on="returned_qty", description="Handed back so far; the rest is still with the employee"),
		f("lifespan_years", "Float", "Lifespan (Years)", precision="2", description="In years; decimals allowed (0.25 = 3 months, 0.5 = 6 months). Sets the expiry date and how far ahead inspections are scheduled. Leave 0 for no expiry."),
		select(
			"holding_status",
			ASSIGNMENT_HOLDING_STATUSES,
			read_only=1,
			allow_on_submit=1,
			in_list_view=1,
			columns=1,
			no_copy=1,
			search_index=1,
		),
		sec("replacement_section", "Replacement", collapsible=1, depends_on="eval:parent.assignment_type=='Replacement' || doc.replaces"),
		f("replacement_reason", "Autocomplete"),
		f(
			"applicable_to_cost_recovery",
			"Check",
			description="Defaults from the reason. Untick to exclude this employee from cost recovery.",
		),
		f(
			"mark_for_disposal",
			"Check",
			"Old Item to Disposal",
			allow_on_submit=1,
			description="The old item is expected back for disposal: it goes on the disposal collection when the new PPE is issued, and is preselected in Return of Old PPE",
		),
		f(
			"old_item_returned",
			"Check",
			"Old Item Collected",
			read_only=1,
			allow_on_submit=1,
			no_copy=1,
			description="Ticked by the system once the old item is received (Return of Old PPE, or the disposal collection is submitted)",
		),
		col("cb_replacement"),
		ro("replaces", "Data", "Replaces (Holding Row)", no_copy=1),
		link("replaces_assignment", "PPE Assignment", "Replaces Assignment", read_only=1, no_copy=1),
		link("source_inspection", "PPE Inspection", read_only=1, no_copy=1),
		ro("covers", "Data", "Covers (Holding Row)", no_copy=1, hidden=1, description="The employee's own item, in repair, that this line stands in for"),
		f("supporting_attachment", "Attach", description="Police abstract, photo, etc. Required by some reasons"),
		sec("issue_section", "Issue", collapsible=1),
		f(
			"rate",
			"Currency",
			options="Company:company:default_currency",
			no_copy=1,
			allow_on_submit=1,
			read_only_depends_on="eval:parent.is_opening!='Yes' || parent.docstatus > 0",
			description="Opening entries: the value per unit when it was issued, for cost reports",
		),
		ro("amount", "Currency", options="Company:company:default_currency", no_copy=1, allow_on_submit=1),
		f(
			"issue_date",
			"Date",
			no_copy=1,
			allow_on_submit=1,
			read_only_depends_on="eval:parent.is_opening!='Yes' || parent.docstatus > 0",
			mandatory_depends_on="eval:parent.is_opening=='Yes'",
			description="Opening entries: when it was actually issued; sets the expiry date",
		),
		ro("expiry_date", "Date", in_list_view=1, columns=1, no_copy=1, allow_on_submit=1),
		f(
			"serial_nos",
			"Small Text",
			"Serial Nos",
			no_copy=1,
			allow_on_submit=1,
			read_only_depends_on="eval:parent.is_opening!='Yes' || parent.docstatus > 0",
			description="One per line, optional. Filled from the PPE Issue; on opening entries, type the numbers on the units the employee already has",
		),
		col("cb_issue"),
		link("stock_entry", "Stock Entry", "Issue Stock Entry", read_only=1, no_copy=1, allow_on_submit=1),
		link("next_inspection", "PPE Inspection", "Next Inspection", read_only=1, no_copy=1, allow_on_submit=1),
		ro("status_changed_on", "Datetime", "Status Changed On", no_copy=1, allow_on_submit=1),
		ro("closing_document_type", "Link", options="DocType", no_copy=1, allow_on_submit=1),
		ro("closing_document", "Dynamic Link", options="closing_document_type", no_copy=1, allow_on_submit=1),
		sec("flags_section", "Approval Flags", collapsible=1),
		ro("over_entitlement", "Check", no_copy=1),
		ro("held_qty", "Float", "Already Holds", no_copy=1, description="Of this item (any size), outside this request"),
		ro("early_replacement", "Check", no_copy=1),
		ro("life_used_percent", "Percent", "Life Used at Replacement (%)", no_copy=1),
		col("cb_flags"),
		f("remarks", "Small Text"),
	],
	istable=1,
)

doctype(
	"PPE Recovery Payment",
	[
		link("payment_entry", "Payment Entry", in_list_view=1, read_only=1),
		f("posting_date", "Date", in_list_view=1, read_only=1),
		f("amount", "Currency", in_list_view=1, read_only=1, options="Company:company:default_currency"),
	],
	istable=1,
)

doctype(
	"PPE Inspection Holding",
	[
		link(
			"item_code",
			"Item",
			reqd=1,
			in_list_view=1,
			columns=2,
			description="One of the PPE items the employee holds now",
		),
		fetched("item_name", "item_code.item_name"),
		link("ppe_assignment", "PPE Assignment", read_only=1),
		ro("ppe_assignment_item", "Data", "Holding Row", hidden=1),
		ro("qty", "Float", "Qty", in_list_view=1, columns=1),
		ro("issue_date", "Date"),
		ro("expiry_date", "Date"),
		ro("holding_status", "Data", "Status Before Inspection"),
		f(
			"serial_nos",
			"Small Text",
			"Serial Nos",
			no_copy=1,
			description="Optional: which unit(s) were inspected, one per line. Needed only when this covers some, not all, of the serial numbers recorded on the holding",
		),
		col("cb1"),
		select(
			"condition",
			["", "Good", "Worn Out", "Damaged", "Not Presented"],
			in_list_view=1,
			columns=2,
		),
		select("action", ["None", "Clean", "Repair", "Replace"], "Recommended Action", default="None", in_list_view=1, columns=2),
		f(
			"replacement_reason",
			"Autocomplete",
			in_list_view=1,
			columns=2,
			depends_on="eval:doc.action=='Replace'",
			mandatory_depends_on="eval:doc.action=='Replace'",
		),
		f("mark_for_disposal", "Check", depends_on="eval:doc.action=='Replace'"),
		f("remarks", "Small Text"),
		f("photo", "Attach Image"),
	],
	istable=1,
)

doctype(
	"PPE Inspection Item",
	[
		ro("checkpoint", "Data", in_list_view=1, columns=3),
		ro("critical", "Check", "Mandatory", in_list_view=1, columns=1, description="A Damaged result here makes the item unfit"),
		ro("guidance", "Small Text"),
		select("condition", ["", "Good", "Worn Out", "Damaged", "Not Applicable"], in_list_view=1, columns=2),
		select("action", ["None", "Clean", "Repair", "Replace"], "Recommended Action", default="None", in_list_view=1, columns=3),
		f("remarks", "Small Text", in_list_view=1, columns=1),
		f("photo", "Attach Image"),
	],
	istable=1,
)

doctype(
	"PPE Disposal Item",
	[
		link("employee", "Employee", read_only=1, in_list_view=1, columns=2),
		fetched("employee_name", "employee.employee_name"),
		link("ppe_assignment", "PPE Assignment", read_only=1, in_list_view=1, columns=2),
		ro("ppe_assignment_item", "Data", "Holding Row", hidden=1),
		link("ppe_inspection", "PPE Inspection", read_only=1),
		col("cb1"),
		link("item_code", "Item", read_only=1, in_list_view=1, columns=2),
		fetched("item_name", "item_code.item_name"),
		ro("qty", "Float", "Qty", in_list_view=1, columns=1),
		f(
			"serial_nos",
			"Small Text",
			"Serial Nos",
			no_copy=1,
			description="Optional: which unit(s), one per line. Needed only when this covers some, not all, of the serial numbers recorded on the holding",
		),
		link("warehouse", "Warehouse", read_only=1, in_list_view=1, columns=2),
		link("collection_stock_entry", "Stock Entry", read_only=1),
		ro("collection_detail", "Data", hidden=1),
	],
	istable=1,
)

doctype(
	"Bulk PPE Assignment Item",
	[
		link("employee", "Employee", reqd=1, in_list_view=1, columns=1),
		fetched("employee_name", "employee.employee_name", in_list_view=1, columns=2),
		link("item_code", "Item", reqd=1, in_list_view=1, columns=2),
		fetched("item_name", "item_code.item_name"),
		f(
			"size",
			"Data",
			"Size",
			in_list_view=1,
			columns=1,
			read_only_depends_on="eval:doc.variant_of || doc.template_item || parent.docstatus > 0",
			description="Sized items (variants): set from the item; use Choose Sizes to pick it. Other items: type the size if it matters, e.g. 42 or XL",
		),
		fetched("variant_of", "item_code.variant_of", "Link", options="Item", hidden=1),
		f("qty", "Float", "Qty", reqd=1, default="1", in_list_view=1, columns=1),
		f(
			"issue_date",
			"Date",
			in_list_view=1,
			columns=1,
			depends_on="eval:parent.is_opening=='Yes'",
			mandatory_depends_on="eval:parent.is_opening=='Yes'",
			description="Opening entries: when this employee was actually issued it; sets the expiry date",
		),
		f(
			"rate",
			"Currency",
			depends_on="eval:parent.is_opening=='Yes'",
			description="Opening entries: the value per unit when it was issued, for cost reports",
		),
		f(
			"serial_nos",
			"Small Text",
			"Serial Nos",
			depends_on="eval:parent.is_opening=='Yes'",
			description="Opening entries, optional: the numbers on the units this employee already has, one per line",
		),
		select("requirement", ["Optional", "Mandatory"], default="Optional"),
		f("lifespan_years", "Float", "Lifespan (Years)", precision="2"),
		link("template_item", "Item", "Kit Item (Template)", read_only=1, description="The sized item this line is one size of"),
		link("warehouse", "Warehouse", description="Leave blank to use the bulk's Issue Warehouse"),
		col("cb1"),
		f("replacement_reason", "Autocomplete", in_list_view=1, columns=1, depends_on="eval:parent.is_opening!='Yes'"),
		ro("replaces", "Data", "Replaces (Holding Row)"),
		link("replaces_assignment", "PPE Assignment", read_only=1),
		f("mark_for_disposal", "Check", "Old Item to Disposal", description="The old item is expected back for disposal"),
		f("disposable", "Check", description="Worn once and not returned"),
		link("created_assignment", "PPE Assignment", read_only=1, no_copy=1, in_list_view=1, columns=1, allow_on_submit=1),
		select("row_status", ["Pending", "Created", "Failed"], default="Pending", read_only=1, no_copy=1, allow_on_submit=1),
		ro("error", "Small Text", no_copy=1, allow_on_submit=1),
	],
	istable=1,
)

CLEANING_LINE_STATUSES = ["Collected", "Cleaning in Progress", "Cleaned", "Returned", "Withdrawn – Unfit", "Sent for Repair"]
DEFECT_CONDITIONS = ["", "No Defect", "Defect Noted"]
DEFECT_RESPONSIBILITY = [
	"",
	"No Defect",
	"Pre-existing",
	"Arose During Cleaning",
	"Cleared During Cleaning",
]

doctype(
	"PPE Cleaning Item",
	[
		link("employee", "Employee", reqd=1, in_list_view=1, columns=2),
		fetched("employee_name", "employee.employee_name", in_list_view=1, columns=2),
		link("item_code", "Item", reqd=1, in_list_view=1, columns=2, description="One of the PPE items the employee holds and is using"),
		link("ppe_assignment", "PPE Assignment", read_only=1),
		ro("ppe_assignment_item", "Data", "Holding Row", hidden=1),
		fetched("item_name", "item_code.item_name"),
		f("qty", "Float", "Qty", default="1", read_only=1),
		f(
			"serial_nos",
			"Small Text",
			"Serial Nos",
			no_copy=1,
			description="Optional: which unit(s), one per line. Needed only when this covers some, not all, of the serial numbers recorded on the holding",
		),
		f("bag_tag_no", "Data", "Bag / Tag No.", in_list_view=1, columns=1),
		col("cb1"),
		select("line_status", CLEANING_LINE_STATUSES, default="Collected", read_only=1, allow_on_submit=1, in_list_view=1, columns=2, no_copy=1),
		select("defect_responsibility", DEFECT_RESPONSIBILITY, read_only=1, allow_on_submit=1, no_copy=1),
		ro("line_cost", "Currency", options="Company:company:default_currency", allow_on_submit=1, no_copy=1),
		sec("received_section", "Received by Cleaner", collapsible=1),
		select("received_condition", DEFECT_CONDITIONS, read_only=1, allow_on_submit=1, no_copy=1),
		ro("received_remarks", "Small Text", allow_on_submit=1, no_copy=1),
		f("received_photo", "Attach Image", read_only=1, allow_on_submit=1, no_copy=1),
		ro("received_on", "Datetime", allow_on_submit=1, no_copy=1),
		ro("cleaned_on", "Datetime", allow_on_submit=1, no_copy=1),
		col("cb_return"),
		select("return_condition", DEFECT_CONDITIONS, read_only=1, allow_on_submit=1, no_copy=1),
		ro("return_remarks", "Small Text", allow_on_submit=1, no_copy=1),
		ro("returned_on", "Datetime", allow_on_submit=1, no_copy=1),
		ro("return_acknowledgement", "Data", "Return Acknowledgement (Biometric Log)", allow_on_submit=1, no_copy=1),
		sec("follow_up_section", "Follow-up", collapsible=1),
		link("ppe_inspection", "PPE Inspection", read_only=1, allow_on_submit=1, no_copy=1),
		link("replacement_assignment", "PPE Assignment", read_only=1, allow_on_submit=1, no_copy=1),
		link("ppe_repair", "PPE Repair", read_only=1, allow_on_submit=1, no_copy=1),
	],
	istable=1,
)

doctype(
	"PPE Cleaning Roster Line",
	[
		link("department", "Department", in_list_view=1),
		link("designation", "Designation", in_list_view=1),
		link("employee", "Employee", in_list_view=1),
		fetched("employee_name", "employee.employee_name"),
		link("item_group", "Item Group", in_list_view=1),
		link("item_code", "Item", "Item", in_list_view=1, description="A sized item covers all its sizes"),
	],
	istable=1,
)

REPAIR_LINE_STATUSES = ["Sent for Repair", "In Repair", "Repaired", "Beyond Repair", "Returned"]

doctype(
	"PPE Repair Item",
	[
		link("item_code", "Item", reqd=1, in_list_view=1, columns=2, description="One of the PPE items the employee holds"),
		fetched("item_name", "item_code.item_name"),
		link("employee", "Employee", read_only=1, hidden=1, description="Always the repair's employee"),
		fetched("employee_name", "employee.employee_name", hidden=1),
		link("ppe_assignment", "PPE Assignment", read_only=1),
		ro("ppe_assignment_item", "Data", "Holding Row", hidden=1),
		f("qty", "Float", "Qty", default="1", read_only=1),
		f(
			"serial_nos",
			"Small Text",
			"Serial Nos",
			no_copy=1,
			description="Optional: which unit(s), one per line. Needed only when this covers some, not all, of the serial numbers recorded on the holding",
		),
		f("reason", "Autocomplete", "Reason", reqd=1, in_list_view=1, columns=2),
		f("applicable_to_cost_recovery", "Check"),
		f("fault_description", "Small Text", reqd=1, in_list_view=1, columns=3),
		f("photo_before", "Attach Image"),
		col("cb1"),
		select("source", ["Manual", "Inspection", "Cleaning"], default="Manual", read_only=1),
		ro("source_reference_type", "Link", options="DocType", hidden=1),
		ro("source_reference", "Dynamic Link", options="source_reference_type"),
		select("line_status", REPAIR_LINE_STATUSES, default="Sent for Repair", read_only=1, allow_on_submit=1, in_list_view=1, columns=2, no_copy=1),
		ro("line_cost", "Currency", options="Company:company:default_currency", allow_on_submit=1, no_copy=1, in_list_view=1, columns=1),
		sec("received_section", "Received by Repairer", collapsible=1),
		select("received_condition", ["", "As Described", "Extra Damage Noted"], read_only=1, allow_on_submit=1, no_copy=1),
		ro("received_remarks", "Small Text", allow_on_submit=1, no_copy=1),
		f("received_photo", "Attach Image", read_only=1, allow_on_submit=1, no_copy=1),
		ro("received_on", "Datetime", allow_on_submit=1, no_copy=1),
		col("cb_outcome"),
		select("repair_outcome", ["", "Repaired", "Beyond Repair"], read_only=1, allow_on_submit=1, no_copy=1),
		ro("repair_remarks", "Small Text", allow_on_submit=1, no_copy=1),
		f("photo_after", "Attach Image", read_only=1, allow_on_submit=1, no_copy=1),
		f("extend_expiry_days", "Int", "Extend Expiry (Days)", allow_on_submit=1, no_copy=1),
		sec("return_section", "Returned to Employee", collapsible=1),
		select("return_condition", DEFECT_CONDITIONS, read_only=1, allow_on_submit=1, no_copy=1),
		ro("return_remarks", "Small Text", allow_on_submit=1, no_copy=1),
		ro("returned_on", "Datetime", allow_on_submit=1, no_copy=1),
		col("cb_follow"),
		link("replacement_assignment", "PPE Assignment", read_only=1, allow_on_submit=1, no_copy=1),
	],
	istable=1,
)

doctype(
	"PPE Repair Material",
	[
		link("item_code", "Item", reqd=1, in_list_view=1, columns=3),
		fetched("item_name", "item_code.item_name", in_list_view=1, columns=2),
		f("qty", "Float", "Qty", reqd=1, default="1", in_list_view=1, columns=1),
		fetched("uom", "item_code.stock_uom", "Link", "UOM", options="UOM"),
		link("warehouse", "Warehouse", reqd=1, in_list_view=1, columns=2),
		ro("rate", "Currency", options="Company:company:default_currency", allow_on_submit=1, no_copy=1),
		ro("amount", "Currency", options="Company:company:default_currency", allow_on_submit=1, no_copy=1, in_list_view=1, columns=2),
	],
	istable=1,
)

EXIT_OUTCOMES = ["", "Return to Store", "Send for Disposal", "Not Returned", "Written Off"]

doctype(
	"PPE Exit Clearance Item",
	[
		link("ppe_assignment", "PPE Assignment", read_only=1, in_list_view=1, columns=2),
		ro("ppe_assignment_item", "Data", "Holding Row", hidden=1),
		link("item_code", "Item", read_only=1, in_list_view=1, columns=2),
		fetched("item_name", "item_code.item_name"),
		ro("qty", "Float", "Qty", in_list_view=1, columns=1),
		ro("returned_qty", "Float", "Returned Qty", allow_on_submit=1, no_copy=1, in_list_view=1, columns=1, description="Handed back so far, over one or more receipts"),
		ro("serial_nos", "Small Text", "Serial Nos", allow_on_submit=1, no_copy=1, description="The serial numbers on this holding that are still out"),
		ro("issue_date", "Date"),
		ro("expiry_date", "Date"),
		ro("issue_value", "Currency", options="Company:company:default_currency"),
		ro("remaining_value", "Currency", options="Company:company:default_currency", in_list_view=1, columns=1),
		col("cb1"),
		select("current_location", ["Employee", "Cleaning", "Repair"], read_only=1, in_list_view=1, columns=1),
		select("return_outcome", EXIT_OUTCOMES, read_only=1, allow_on_submit=1, in_list_view=1, columns=2, no_copy=1),
		ro("condition_remarks", "Small Text", allow_on_submit=1, no_copy=1),
		f("applicable_to_cost_recovery", "Check", allow_on_submit=1, no_copy=1),
		ro("processed_on", "Datetime", "Settled On", allow_on_submit=1, no_copy=1, description="When the row was fully returned, written off or marked Not Returned"),
		link("stock_entry", "Stock Entry", read_only=1, allow_on_submit=1, no_copy=1),
		sec("write_off_section", "Write-off", collapsible=1, depends_on="eval:doc.return_outcome=='Written Off'"),
		ro("write_off_reason", "Small Text", allow_on_submit=1, no_copy=1),
		link("written_off_by", "User", read_only=1, allow_on_submit=1, no_copy=1),
		ro("written_off_on", "Datetime", allow_on_submit=1, no_copy=1),
	],
	istable=1,
)


# ════════════════════════════════════════════════════════════════════════════
# Shared section: cost recovery (Assignment, Repair, Exit Clearance)
# ════════════════════════════════════════════════════════════════════════════


def charge_fields(final_dues=False):
	methods = ["", "Payroll Deduction", "Direct Payment"] + (["Final Dues"] if final_dues else [])
	opts = "Company:company:default_currency"
	return [
		tab("charge_tab", "Cost Recovery", depends_on="eval:doc.has_chargeable_lines"),
		ro("has_chargeable_lines", "Check", hidden=1, no_copy=1, allow_on_submit=1),
		sec("charge_section", "Charge"),
		select(
			"charge_status",
			[
				"",
				"Pending Show-Cause",
				"Show-Cause Issued",
				"Response Received",
				"Approved",
				"Waived",
				"Partly Recovered",
				"Recovered",
				"Written Off",
			],
			read_only=1,
			allow_on_submit=1,
			no_copy=1,
			in_standard_filter=1,
		),
		ro("computed_amount", "Currency", options=opts, allow_on_submit=1, no_copy=1),
		f("approved_amount", "Currency", options=opts, read_only=1, allow_on_submit=1, no_copy=1),
		ro("recovered_amount", "Currency", options=opts, allow_on_submit=1, no_copy=1),
		ro("outstanding_amount", "Currency", options=opts, allow_on_submit=1, no_copy=1),
		col("cb_charge"),
		ro("show_cause_date", "Date", "Show-Cause Date", allow_on_submit=1, no_copy=1),
		select(
			"employee_response",
			["", "Accepts the Charge", "Disputes the Charge", "No Response"],
			read_only=1,
			allow_on_submit=1,
			no_copy=1,
		),
		ro("response_date", "Date", allow_on_submit=1, no_copy=1),
		f("response_evidence", "Attach", "Signed Response", read_only=1, allow_on_submit=1, no_copy=1),
		ro("response_remarks", "Small Text", allow_on_submit=1, no_copy=1),
		sec("decision_section", "Decision", depends_on="eval:doc.approved_by"),
		select("recovery_method", methods, read_only=1, allow_on_submit=1, no_copy=1),
		ro("installments", "Int", allow_on_submit=1, no_copy=1, depends_on="eval:doc.recovery_method=='Payroll Deduction'"),
		ro("first_payroll_date", "Date", allow_on_submit=1, no_copy=1, depends_on="eval:doc.recovery_method=='Payroll Deduction'"),
		ro("decision_remarks", "Small Text", allow_on_submit=1, no_copy=1),
		col("cb_decision"),
		link("approved_by", "User", "Decided By", read_only=1, allow_on_submit=1, no_copy=1),
		ro("approved_on", "Datetime", "Decided On", allow_on_submit=1, no_copy=1),
		sec(
			"consent_section",
			"Consent",
			depends_on="eval:in_list(['Payroll Deduction','Final Dues'], doc.recovery_method)",
		),
		ro("consent_form_generated_on", "Datetime", allow_on_submit=1, no_copy=1),
		f("signed_consent_form", "Attach", allow_on_submit=1, no_copy=1),
		col("cb_consent"),
		link("additional_salary", "Additional Salary", read_only=1, allow_on_submit=1, no_copy=1),
	]
	+ (
		[link("full_and_final_statement", "Full and Final Statement", read_only=1, allow_on_submit=1, no_copy=1)]
		if final_dues
		else []
	)
	+ [
		sec("direct_payment_section", "Direct Payment", depends_on="eval:doc.recovery_method=='Direct Payment'"),
		link("recovery_journal_entry", "Journal Entry", read_only=1, allow_on_submit=1, no_copy=1),
		f("payment_entries", "Table", options="PPE Recovery Payment", read_only=1, allow_on_submit=1, no_copy=1),
	]


TIMELINE = [
	tab("activity_tab", "PPE Activity"),
	f("activity_html", "HTML", "Activity"),
]

# PPE Assignment: the form's Stats and Connections, then where the request is (an overview, not a log)
TIMELINE_WITH_DASHBOARD = [
	tab("activity_tab", "Connections", show_dashboard=1),
	sec("activity_log_section", "Progress"),
	f("activity_html", "HTML", "Progress"),
]


# ════════════════════════════════════════════════════════════════════════════
# Masters & documents
# ════════════════════════════════════════════════════════════════════════════

doctype(
	"PPE Settings",
	[
		tab("general_tab", "General"),
		f(
			"ppe_item_groups",
			"Table MultiSelect",
			"PPE Item Groups",
			"PPE Item Group",
			description="Items in these groups, or in child groups under them, are PPE and can go on kits and assignments",
		),
		sec("route_section"),
		f(
			"restrict_ppe_items_to_ppe_route",
			"Check",
			"Restrict PPE Items to PPE Route",
			description="Blocks Material Requests and Stock Entries that issue PPE items unless they come from a PPE document. Transfers between warehouses or branches, receipts and purchases are unaffected.",
		),
		col("cb_route"),
		link(
			"ppe_route_bypass_role",
			"Role",
			"PPE Route Bypass Role",
			depends_on="restrict_ppe_items_to_ppe_route",
			description="Allowed past the restriction, e.g. for stock corrections",
		),
		tab("company_tab", "Company Defaults"),
		f("company_defaults", "Table", options="PPE Company Default"),
		tab("issue_tab", "Issue & Replacement"),
		f(
			"ppe_approver_mandatory",
			"Check",
			"PPE Approver Mandatory in PPE Assignment",
			description="Set approvers on the Employee (PPE Approver) or on the Department (PPE Approver table).",
		),
		f(
			"allow_over_kit",
			"Check",
			"Allow Requests Over the Kit",
			description="Off: a request that would leave the employee holding more than their PPE Kit allows cannot be saved; raise a Replacement for worn, lost or damaged items instead. On: it goes to the approver, flagged.",
		),
		f(
			"over_kit_allowance",
			"Percent",
			"Over-Kit Allowance (%)",
			depends_on="allow_over_kit",
			description="How far above the kit a request may go, e.g. 50: a kit of 2 allows up to 3. Above it the request cannot be saved. Blank: no limit, only flagged for the approver.",
		),
		f(
			"early_replacement_warning",
			"Percent",
			"Early Replacement Warning (% of Lifespan Used)",
			default="50",
			description="Replacements made before this share of the item's life has passed are flagged for the approver",
		),
		col("cb_approval_settings"),
		select(
			"material_request_action",
			["Create and Submit", "Create as Draft", "Do Not Create"],
			"Material Request on Approval",
			default="Create and Submit",
			description="Raised for the store when a PPE Assignment is approved. Create as Draft leaves it unsubmitted and notifies the PPE Approver to review and submit it.",
		),
		select(
			"purchase_request_action",
			["Create and Submit", "Create as Draft", "Do Not Create"],
			"Purchase Material Request on Shortage",
			default="Create and Submit",
			description="Raised when the issue warehouse is short. Create as Draft leaves it unsubmitted and notifies the PPE Approver.",
		),
		f(
			"warehouse_per_item_row",
			"Check",
			"Warehouse per Item Row",
			description="On: each line of a PPE Assignment can come from its own warehouse. Off: every line uses the Issue Warehouse and the column is hidden.",
		),
		select(
			"ppe_return_rate",
			["Zero", "Remaining Value", "Original Issue Rate", "Current Valuation Rate", "Last Purchase Rate"],
			"PPE Return Rate",
			default="Zero",
			description="Value of PPE returned to the store, per unit. Zero: expensed on issue, back at no value. Remaining Value: the issue value left by remaining life. Original Issue Rate: as issued. Current Valuation Rate: the store's valuation rate for the item now. Last Purchase Rate: the item's last purchase price (its valuation rate if it was never bought).",
		),
		sec("automation_section"),
		f(
			"allow_opening_entries",
			"Check",
			"Allow Opening Entries",
			description="Lets PPE Managers record PPE issued before go-live on a PPE Assignment (Opening Entry). Switch off once the offline records are in.",
		),
		f(
			"auto_create_expiry_replacements",
			"Check",
			"Auto-create Replacement Drafts on Expiry",
			description="The daily job drafts a Replacement assignment for each holding that expires",
		),
		col("cb_automation"),
		f(
			"allow_visitor_covers",
			"Check",
			"Allow PPE for Visitors",
			description="A Temporary Cover can be for a visitor, with a host employee responsible for them",
		),
		f(
			"visitor_cover_approval",
			"Check",
			"Visitor PPE Needs Approval",
			depends_on="allow_visitor_covers",
			description="On: a visitor's cover goes to the host's PPE Approver. Off: it is approved when submitted.",
		),
		sec("notification_section", "Email Templates", collapsible=1),
		link(
			"ppe_approval_notification_template",
			"Email Template",
			"Approval Request",
			description="Emailed to the PPE Approver when a request reaches them (Follow via Email)",
		),
		link(
			"ppe_approver_change_notification_template",
			"Email Template",
			"Approver Changed",
			description="Emailed to the previous PPE Approver when a request moves to someone else (Follow via Email)",
		),
		col("cb_notification"),
		link(
			"ppe_status_notification_template",
			"Email Template",
			"Approved or Rejected",
			description="Emailed to the employee and requester when a request is approved or rejected",
		),
		sec("reasons_section"),
		f(
			"replacement_reasons",
			"Table",
			options="PPE Replacement Reason",
			description="A reason already used on a submitted document can be disabled but not renamed or removed, so reports by reason never shift.",
		),
		tab("acknowledgement_tab", "Acknowledgement"),
		select("acknowledgement_timing", ["Before Issue", "After Issue"], default="After Issue"),
		f(
			"acknowledgement_window_days",
			"Int",
			"Acknowledgement Window (Days)",
			default="3",
			depends_on="eval:doc.acknowledgement_timing=='After Issue'",
			description="Overdue acknowledgements are escalated by the daily job",
		),
		col("cb_ack"),
		f(
			"enable_biometric_acknowledgement",
			"Check",
			description="Requires Upande TA. A verified biometric punch on the PPE Issue stock entry acknowledges the assignment.",
		),
		tab("inspection_tab", "Inspection"),
		f("auto_create_inspection_schedule", "Check", "Auto-create Inspection Schedule on Issue"),
		f(
			"inspection_interval_percent",
			"Percent",
			"Inspect Every (% of Lifespan)",
			default="25",
			description="Schedules created on issue: 25% checks a 1-year item at 3, 6 and 9 months. No check is scheduled at expiry; the item is replaced then.",
		),
		col("cb_inspection"),
		f(
			"early_inspection_days",
			"Int",
			"Early Inspection Window (Days)",
			default="0",
			non_negative=1,
			description="How many days before its Due Date a scheduled inspection can be done. 0: only on or after the Due Date. Until then it can only be rescheduled.",
		),
		f(
			"schedule_horizon_months",
			"Int",
			"Lifespan for Items Without Expiry (Months)",
			default="12",
			description="Items with no lifespan are scheduled as if they lasted this long",
		),
		tab("cleaning_repair_tab", "Cleaning, Repair & Disposal"),
		f("enable_ppe_cleaning", "Check", "Enable PPE Cleaning", description="Shows PPE Cleaning and the roster; turns on the In Cleaning holding status"),
		f("enable_ppe_repair", "Check", "Enable PPE Repair", description="Shows PPE Repair and the Send for Repair buttons; turns on the In Repair holding status"),
		col("cb_modules"),
		link(
			"repair_service_item",
			"Item",
			"Repair Service Item",
			depends_on="enable_ppe_repair",
			description="Non-stock item used on purchase requests for external repair services",
		),
		link(
			"disposal_service_item",
			"Item",
			"Disposal Service Item",
			description="Non-stock item used on purchase requests for PPE disposal services",
		),
		tab("charges_tab", "Cost Recovery"),
		f(
			"enable_ppe_charges",
			"Check",
			"Enable PPE Charges",
			description="OSHA 2007 s.6 bars deductions for PPE provided under the Act. Switch on only after the client's HR or legal advisor confirms charges for loss or damage through the employee's own fault, after show-cause (Employment Act s.19).",
		),
		link("charge_approver_role", "Role", default="HR Manager", depends_on="enable_ppe_charges", mandatory_depends_on="enable_ppe_charges"),
		link("ppe_deduction_salary_component", "Salary Component", "PPE Deduction Salary Component", depends_on="enable_ppe_charges"),
		col("cb_charges"),
		select("charge_basis", ["Remaining Life Value", "Full Cost"], default="Remaining Life Value", depends_on="enable_ppe_charges"),
		f("max_deduction_installments", "Int", default="3", depends_on="enable_ppe_charges"),
		tab("exit_tab", "Exit Clearance"),
		f("auto_create_exit_clearance", "Check", description="Draft on Employee Separation, relieving date or status Left"),
		f("exit_return_waiting_period", "Int", "Exit Return Waiting Period (Days)", default="7", description="Before open rows can be set to Not Returned"),
		col("cb_exit"),
		f("onboarding_activity", "Data", "Onboarding Activity", description="Activity name, or part of it, e.g. PPE Issue. Completed when the initial PPE is fully issued. Blank: onboarding is not updated."),
		f("separation_activity", "Data", "Separation Activity", description="Activity name, or part of it, e.g. PPE Clearance. Completed when the exit clearance is Cleared or Closed. Blank: separation is not updated."),
	],
	issingle=1,
)

doctype(
	"PPE Kit",
	[
		f("kit_name", "Data", reqd=1, unique=1, description="e.g. Sprayer – Female"),
		link("company", "Company", reqd=1, in_list_view=1, in_standard_filter=1, remember_last_selected_value=1),
		f("enabled", "Check", default="1", in_list_view=1),
		f(
			"disposable_kit",
			"Check",
			"Disposable Kit",
			in_list_view=1,
			description="Every item is disposable: worn once, not returned. A disposable kit is not matched to employees; it is picked on the assignment (Get > Disposable Kit), and the criteria below only limit who it is offered for. Any number may share criteria.",
		),
		col("cb1"),
		f("description", "Small Text"),
		sec("criteria_section", "Who Is Entitled"),
		link(
			"department",
			"Department",
			in_list_view=1,
			in_standard_filter=1,
			description="Blank criteria match any employee. The kit with the most matching criteria wins; a kit with only Company set is the company-wide base and is added to it.",
		),
		link("designation", "Designation", in_list_view=1, in_standard_filter=1),
		link("branch", "Branch", in_standard_filter=1),
		col("cb2"),
		link("employment_type", "Employment Type"),
		link("gender", "Gender"),
		sec("items_section", "Items"),
		f("items", "Table", options="PPE Kit Item", reqd=1),
		ro("specificity", "Int", hidden=1),
	],
	autoname="field:kit_name",
	title_field="kit_name",
	search_fields="company,department,designation",
)

doctype(
	"PPE Inspection Template",
	[
		f("template_name", "Data", reqd=1, unique=1, description="e.g. Safety Boots – Monthly"),
		link("item_group", "Item Group", reqd=1, in_list_view=1, in_standard_filter=1),
		link(
			"item_code",
			"Item",
			"Item",
			in_list_view=1,
			in_standard_filter=1,
			description="Only where one item needs its own checklist; a sized item covers all its sizes. It is used before the item group's default.",
		),
		f("is_default", "Check", in_list_view=1, description="The default for this item, or, with no item set, for this item group and its child groups"),
		col("cb1"),
		select(
			"frequency",
			["", "Weekly", "Monthly", "Quarterly", "Custom"],
			in_list_view=1,
			description="Only for schedules you create by hand for this template. Schedules created on issue follow the PPE's lifespan.",
		),
		f(
			"custom_frequency_days",
			"Int",
			"Custom Frequency (Days)",
			depends_on="eval:doc.frequency=='Custom'",
			mandatory_depends_on="eval:doc.frequency=='Custom'",
		),
		f("disabled", "Check"),
		sec("checkpoints_section", "Checkpoints"),
		f("checkpoints", "Table", options="PPE Inspection Template Item", reqd=1),
	],
	autoname="field:template_name",
	title_field="template_name",
)

doctype(
	"PPE Assignment",
	[
		naming_series("PPE-ASN-.YYYY.-"),
		select(
			"assignment_type",
			["", "Initial Issue", "Replacement", "Additional Issue", "Temporary Cover"],
			reqd=1,
			in_list_view=1,
			in_standard_filter=1,
			description="Temporary Cover: PPE lent for a while, to an employee (e.g. while their own item is in repair) or to a visitor. It is expected back by the Return By date.",
		),
		select(
			"cover_for",
			["", "Employee", "Visitor"],
			"Cover For",
			depends_on="eval:doc.assignment_type=='Temporary Cover'",
			mandatory_depends_on="eval:doc.assignment_type=='Temporary Cover'",
			description="Who the cover is for: one of your employees, or a visitor",
		),
		link(
			"employee",
			"Employee",
			in_standard_filter=1,
			search_index=1,
			depends_on="eval:!(doc.assignment_type=='Temporary Cover' && doc.cover_for=='Visitor')",
			mandatory_depends_on="eval:!(doc.assignment_type=='Temporary Cover' && doc.cover_for=='Visitor')",
		),
		fetched("employee_name", "employee.employee_name", label="Employee Name", in_list_view=1, in_global_search=1),
		link(
			"ppe_kit",
			"PPE Kit",
			"PPE Kit",
			depends_on="eval:doc.assignment_type!='Replacement' || doc.ppe_kit",
			read_only_depends_on="eval:doc.assignment_type=='Replacement'",
			description="Matched to the employee. Picking another replaces the items; once saved, it asks for a reason and the change is logged.",
		),
		col("cb_header"),
		f("posting_date", "Date", reqd=1, default="Today", in_list_view=1),
		f(
			"cover_return_date",
			"Date",
			"Return By",
			allow_on_submit=1,
			depends_on="eval:doc.assignment_type=='Temporary Cover' && !((doc.items || []).filter((d) => d.item_code).length && (doc.items || []).filter((d) => d.item_code).every((d) => d.disposable))",
			mandatory_depends_on="eval:doc.assignment_type=='Temporary Cover' && !((doc.items || []).filter((d) => d.item_code).length && (doc.items || []).filter((d) => d.item_code).every((d) => d.disposable))",
			description="When the cover is expected back. Not needed when every item is disposable (nothing comes back).",
		),
		link("company", "Company", reqd=1, in_standard_filter=1, fetch_from="employee.company", fetch_if_empty=1),
		sec("visitor_section", "Visitor", depends_on="eval:doc.assignment_type=='Temporary Cover' && doc.cover_for=='Visitor'"),
		select(
			"visitor_type",
			["", "Customer", "Supplier", "Prospect", "Other"],
			"Visitor Type",
			mandatory_depends_on="eval:doc.assignment_type=='Temporary Cover' && doc.cover_for=='Visitor'",
		),
		f(
			"visitor_party",
			"Dynamic Link",
			"Visitor",
			"visitor_type",
			depends_on="eval:in_list(['Customer','Supplier','Prospect'], doc.visitor_type)",
			mandatory_depends_on="eval:in_list(['Customer','Supplier','Prospect'], doc.visitor_type)",
		),
		f(
			"visitor_name",
			"Data",
			"Visitor Name",
			depends_on="eval:doc.visitor_type",
			read_only_depends_on="eval:in_list(['Customer','Supplier','Prospect'], doc.visitor_type)",
			mandatory_depends_on="eval:doc.visitor_type=='Other'",
			in_global_search=1,
		),
		col("cb_visitor"),
		f("visitor_id_number", "Data", "ID / Passport Number"),
		f("visitor_phone", "Data", "Phone", options="Phone"),
		link(
			"host_employee",
			"Employee",
			"Host Employee",
			mandatory_depends_on="eval:doc.assignment_type=='Temporary Cover' && doc.cover_for=='Visitor'",
			description="Responsible for the visitor; the approver and cost center come from them",
		),
		fetched("host_employee_name", "host_employee.employee_name", label="Host Name"),
		sec(
			"approval_section",
			"Approval",
		),
		link(
			"ppe_approver",
			"User",
			"PPE Approver",
			in_standard_filter=1,
			ignore_user_permissions=1,
			search_index=1,
			description="Choose from the PPE Approvers set on the Employee or their Department. Only they can approve or reject, then Submit. With Follow via Email, they are emailed once chosen and saved.",
		),
		ro("ppe_approver_name", "Data", "PPE Approver Name"),
		col("cb_approval"),
		select(
			"approval_status",
			["Open", "Approved", "Rejected"],
			default="Open",
			in_standard_filter=1,
			no_copy=1,
			description="As on Leave Application: only the PPE Approver can set it to Approved or Rejected, then Submit",
		),
		f(
			"approver_remarks",
			"Small Text",
			"Rejection Reason",
			no_copy=1,
			depends_on="eval:doc.approval_status=='Rejected'",
			mandatory_depends_on="eval:doc.approval_status=='Rejected'",
		),
		f(
			"follow_via_email",
			"Check",
			"Follow via Email",
			default="1",
			allow_on_submit=1,
			print_hide=1,
			description="Send emails, using the templates in PPE Settings: to the PPE Approver when the request needs their approval; to the new and previous approver if the approver changes; and to the employee and the person who raised it once it is approved or rejected. In-app notifications are sent either way.",
		),
		sec("items_section"),
		f("approval_summary", "HTML", "Approval Summary"),
		f("items", "Table", options="PPE Assignment Item", reqd=1, allow_on_submit=1),
		ro("total_qty", "Float", "Total Qty", no_copy=1),
		money("total_issued_value", "Total Issued Value", read_only=1, no_copy=1, allow_on_submit=1, options="Company:company:default_currency"),
		f("remarks", "Small Text"),
		tab("acknowledgement_tab", "Acknowledgement"),
		select("acknowledgement_status", ["Pending", "Acknowledged", "Refused", "Not Required"], default="Pending", read_only=1, allow_on_submit=1, no_copy=1, in_standard_filter=1),
		select(
			"acknowledgement_method",
			["", "Printed and Signed", "Biometric", "On-screen Signature"],
			"Method",
			read_only=1,
			allow_on_submit=1,
			no_copy=1,
		),
		ro("acknowledged_on", "Datetime", allow_on_submit=1, no_copy=1),
		link("acknowledged_by", "User", "Recorded By", read_only=1, allow_on_submit=1, no_copy=1),
		ro("acknowledgement_due_date", "Date", allow_on_submit=1, no_copy=1),
		col("cb_ack"),
		f("signed_copy", "Attach", read_only=1, allow_on_submit=1, no_copy=1, description="Scanned paper form"),
		f("signature", "Signature", read_only=1, allow_on_submit=1, no_copy=1),
		ro("biometric_reference", "Data", "Biometric Reference", allow_on_submit=1, no_copy=1, description="Biometric Logs record (Upande TA)"),
		ro("refusal_reason", "Small Text", allow_on_submit=1, no_copy=1, depends_on="eval:doc.acknowledgement_status=='Refused'"),
		sec(
			"policy_section",
			"Policy",
		),
		link(
			"policy",
			"Terms and Conditions",
			"Policy",
			allow_on_submit=1,
			description="The policy the employee acknowledges. Defaults from PPE Settings; another Terms and Conditions can be picked until the employee has acknowledged.",
		),
		f("policy_terms", "Text Editor", "Policy Preview", read_only=1, fetch_from="policy.terms", allow_on_submit=1, print_hide=1),
	]
	+ charge_fields()
	# More Info sits just before Connections
	+ [
		tab("more_info_tab", "More Info"),
		sec("opening_section", "Opening Entry", collapsible=1, collapsible_depends_on="eval:doc.is_opening=='Yes'"),
		select(
			"is_opening",
			["No", "Yes"],
			"Is Opening",
			default="No",
			no_copy=1,
			print_hide=1,
			description="Yes: PPE the employee already had before this system. Recorded with its real issue dates; no approval, store request or stock issue.",
		),
		sec("status_section", "Status", collapsible=1),
		select(
			"status",
			["Draft", "Pending Approval", "Approved", "Rejected", "Partly Issued", "Issued", "On Hold", "Closed", "Cancelled"],
			default="Draft",
			read_only=1,
			no_copy=1,
			allow_on_submit=1,
			in_standard_filter=1,
			search_index=1,
		),
		# Status > Hold / Close, as on a Purchase Order
		f("on_hold", "Check", hidden=1, read_only=1, allow_on_submit=1, no_copy=1),
		f("manually_closed", "Check", hidden=1, read_only=1, allow_on_submit=1, no_copy=1),
		ro(
			"status_reason",
			"Small Text",
			"Hold / Close Reason",
			allow_on_submit=1,
			no_copy=1,
			depends_on="eval:doc.on_hold || doc.manually_closed",
		),
		select(
			"cover_status",
			["", "On Cover", "Returned", "Kept by Employee", "Not Returned"],
			read_only=1,
			allow_on_submit=1,
			no_copy=1,
			depends_on="eval:doc.assignment_type=='Temporary Cover' || doc.cover_status",
			description="A cover is expected back. Kept by Employee (only when agreed) turns it into an Additional Issue; Not Returned marks it lost.",
		),
		col("cb_status"),
		# Progress bars, as % Received / % Billed on a Purchase Order
		f("per_issued", "Percent", "% Issued", read_only=1, no_copy=1, allow_on_submit=1, print_hide=1, in_list_view=1, description="Issued qty out of the qty requested"),
		f("per_returned", "Percent", "% Returned", read_only=1, no_copy=1, allow_on_submit=1, print_hide=1, in_list_view=1, description="Handed back (to the store or for disposal) out of the qty issued"),
		sec("employee_snapshot_section", "Employee at Time of Request", collapsible=1),
		link("department", "Department", read_only=1, fetch_from="employee.department", in_standard_filter=1),
		link("designation", "Designation", read_only=1, fetch_from="employee.designation"),
		col("cb_snapshot"),
		link("branch", "Branch", read_only=1, fetch_from="employee.branch"),
		link("gender", "Gender", read_only=1, fetch_from="employee.gender"),
		link("employment_type", "Employment Type", read_only=1, fetch_from="employee.employment_type"),
		sec("stock_section", "Stock & Accounting", collapsible=1),
		link(
			"issue_warehouse",
			"Warehouse",
			"Issue Warehouse",
			description="Defaults from PPE Settings. Needed when the request goes to the store, not to save it.",
		),
		link("cost_center", "Cost Center", description="From the employee's Payroll Cost Center, else their Department's, else PPE Settings"),
		col("cb_stock"),
		link("material_request", "Material Request", read_only=1, no_copy=1, allow_on_submit=1),
		link("purchase_material_request", "Material Request", "Purchase Material Request", read_only=1, no_copy=1, allow_on_submit=1),
		# ERPNext adds every Accounting Dimension here (hooks: accounting_dimension_doctypes)
		sec("accounting_dimensions_section", "Accounting Dimensions", collapsible=1),
		col("dimension_col_break"),
		sec("source_section", "Source", collapsible=1),
		link("employee_onboarding", "Employee Onboarding", read_only=1, no_copy=1, description="The employee's onboarding whose PPE activity this initial issue completes"),
		link("bulk_ppe_assignment", "Bulk PPE Assignment", read_only=1, no_copy=1),
		link("source_doctype", "DocType", "Source Document Type", read_only=1, no_copy=1),
		f("source_name", "Dynamic Link", "Source Document", "source_doctype", read_only=1, no_copy=1),
		col("cb_source"),
		amended_from("PPE Assignment"),
	]
	+ TIMELINE_WITH_DASHBOARD,
	autoname="naming_series:",
	is_submittable=1,
	title_field="employee_name",
	search_fields="employee,employee_name,assignment_type,status",
	show_title_field_in_link=1,
	sort_field="posting_date",
)

INSPECTION_OUTCOMES = ["Draft", "Fit for Use", "Fit – Monitor", "Unfit – Replace", "Cancelled"]

doctype(
	"PPE Inspection",
	[
		naming_series("PPE-INS-.YYYY.-"),
		select(
			"inspection_type",
			["Standard Check", "Scheduled Check"],
			reqd=1,
			default="Standard Check",
			in_list_view=1,
			in_standard_filter=1,
			set_only_once=1,
			description="Standard Check: everything the employee holds, checked item by item; this is where replacements are decided. Scheduled Check: one item against its template's checkpoints, from an inspection schedule.",
		),
		link("employee", "Employee", reqd=1, in_standard_filter=1, search_index=1),
		fetched("employee_name", "employee.employee_name", in_list_view=1),
		link("company", "Company", fetch_from="employee.company", read_only=1),
		link(
			"item_code",
			"Item",
			in_list_view=1,
			in_standard_filter=1,
			depends_on="eval:doc.inspection_type=='Scheduled Check'",
			description="One of the PPE items the employee holds now",
		),
		link(
			"ppe_assignment",
			"PPE Assignment",
			"PPE Assignment",
			read_only=1,
			depends_on="eval:doc.inspection_type=='Scheduled Check'",
			description="Filled in from the item picked",
		),
		f("ppe_assignment_item", "Data", "Holding Row", hidden=1),
		fetched("item_name", "item_code.item_name", depends_on="eval:doc.inspection_type=='Scheduled Check'"),
		col("cb1"),
		f(
			"scheduled_date",
			"Date",
			"Due Date",
			in_list_view=1,
			search_index=1,
			description="When the check is due. Set a future date to schedule it; leave blank for a check done now.",
		),
		# Required when the check is done (submit), so a planned check can be saved and rescheduled
		f("inspection_date", "Date", "Inspected On", default="Today"),
		link("inspector", "Employee"),
		fetched("inspector_name", "inspector.employee_name"),
		select("outcome", INSPECTION_OUTCOMES, default="Draft", in_list_view=1, in_standard_filter=1, allow_on_submit=0, no_copy=1),
		# What the checklist points to; kept to tell an inspector's own decision from it, shown only when they differ
		ro("suggested_outcome", "Data", no_copy=1, hidden=1),
		sec("holdings_section", "PPE Held by the Employee", depends_on="eval:doc.inspection_type=='Standard Check'"),
		f("get_holdings", "Button", "Get Employee's PPE", depends_on="eval:doc.docstatus==0"),
		f(
			"holdings",
			"Table",
			"Items",
			options="PPE Inspection Holding",
			mandatory_depends_on="eval:doc.inspection_type=='Standard Check'",
			description="Record each item's condition where it can be checked (it may be lost or not presented). The Recommended Action decides what follows: items marked Replace go into one draft Replacement assignment when you submit.",
		),
		sec("schedule_section", "Schedule & Template", collapsible=1, depends_on="eval:doc.inspection_type=='Scheduled Check'"),
		select(
			"recurrence",
			["None", "PPE Lifespan", "Template Frequency"],
			"Repeat",
			default="None",
			description="On submit, plan the next check: PPE Lifespan (set on issue) or the template's Frequency.",
		),
		ro("is_planned", "Check", "Planned", no_copy=1, description="Created by the app on issue or after the previous check"),
		link("inspection_template", "PPE Inspection Template"),
		col("cb_src"),
		link("source_doctype", "DocType", "Source Document Type", read_only=1),
		f("source_name", "Dynamic Link", "Source Document", "source_doctype", read_only=1),
		sec("checkpoints_section", "Checkpoints", depends_on="eval:doc.inspection_type=='Scheduled Check'"),
		f("checkpoints", "Table", options="PPE Inspection Item"),
		sec("findings_section", "Findings"),
		select("wearing_ppe_at_inspection", ["", "Yes", "Partially", "No"], "Wearing PPE at Inspection", description="Evidence for OSHA s.13"),
		f(
			"replacement_reason",
			"Autocomplete",
			depends_on="eval:doc.inspection_type=='Scheduled Check' && doc.outcome=='Unfit – Replace'",
			mandatory_depends_on="eval:doc.inspection_type=='Scheduled Check' && doc.outcome=='Unfit – Replace'",
		),
		f("mark_for_disposal", "Check", depends_on="eval:doc.inspection_type=='Scheduled Check' && doc.outcome=='Unfit – Replace'"),
		col("cb_find"),
		f("remarks", "Small Text"),
		sec("follow_up_section", "Follow-up", collapsible=1),
		link("replacement_assignment", "PPE Assignment", read_only=1, no_copy=1, allow_on_submit=1),
		link("ppe_repair", "PPE Repair", read_only=1, no_copy=1, allow_on_submit=1),
		col("cb_follow"),
		amended_from("PPE Inspection"),
	],
	autoname="naming_series:",
	is_submittable=1,
	title_field="employee_name",
	search_fields="employee_name,item_code,outcome",
	sort_field="inspection_date",
)

doctype(
	"PPE Disposal",
	[
		naming_series("PPE-DSP-.YYYY.-"),
		link("company", "Company", reqd=1, in_standard_filter=1),
		f("disposal_warehouses", "Table MultiSelect", options="PPE Disposal Warehouse", reqd=1, description="Defaults to the company's disposal warehouse"),
		col("cb1"),
		f("disposal_date", "Date", reqd=1, default="Today", in_list_view=1),
		link(
			"disposer",
			"Supplier",
			in_list_view=1,
			in_standard_filter=1,
			allow_on_submit=1,
			description="Needed to submit; should hold a NEMA licence for contaminated PPE. When procurement buys the disposal service, it is taken from the Purchase Order's supplier.",
		),
		select("disposal_method", ["", "Incineration", "Landfill", "Recycling", "Return to Supplier", "Other"], reqd=1, in_list_view=1),
		select("status", ["Draft", "Disposed", "Cancelled"], default="Draft", read_only=1, no_copy=1, in_standard_filter=1),
		sec("items_section", "Items"),
		f("items", "Table", options="PPE Disposal Item", reqd=1),
		ro("total_qty", "Float", "Total Qty"),
		f("total_weight", "Float", "Total Weight (kg)"),
		sec("evidence_section", "Evidence"),
		f("waste_transfer_note_no", "Data", "Waste Transfer Note No."),
		f("disposal_certificate", "Attach", allow_on_submit=1),
		col("cb2"),
		link("stock_entry", "Stock Entry", read_only=1, no_copy=1, allow_on_submit=1),
		sec("procurement_section", "Procurement", collapsible=1),
		link(
			"service_request",
			"Material Request",
			"Service Request",
			read_only=1,
			allow_on_submit=1,
			no_copy=1,
			description="Purchase request for the disposal service; procurement takes it through RFQ, Purchase Order, Receipt and Invoice",
		),
		col("cb_procurement"),
		f(
			"disposal_cost",
			"Currency",
			read_only=1,
			allow_on_submit=1,
			no_copy=1,
			options="Company:company:default_currency",
			description="As invoiced, else as ordered, else as requested",
		),
		amended_from("PPE Disposal"),
	],
	autoname="naming_series:",
	is_submittable=1,
	sort_field="disposal_date",
)

doctype(
	"Bulk PPE Assignment",
	[
		naming_series("PPE-BLK-.YYYY.-"),
		link("company", "Company", reqd=1, in_standard_filter=1),
		select("assignment_type", ["Initial Issue", "Replacement", "Additional Issue"], reqd=1, default="Initial Issue", in_list_view=1),
		select(
			"is_opening",
			["No", "Yes"],
			"Is Opening",
			default="No",
			no_copy=1,
			in_standard_filter=1,
			description="Yes: PPE employees already had before this system. Each row needs the date it was issued. One opening assignment per employee is recorded straight away; no approval, store request or stock issue.",
		),
		col("cb1"),
		f("posting_date", "Date", reqd=1, default="Today", in_list_view=1),
		select("status", ["Draft", "Submitted", "In Progress", "Completed", "Partly Failed", "Cancelled"], default="Draft", read_only=1, no_copy=1, allow_on_submit=1, in_standard_filter=1),
		link("issue_warehouse", "Warehouse"),
		link("material_request", "Material Request", "Consolidated Material Request", read_only=1, no_copy=1, allow_on_submit=1),
		link("purchase_material_request", "Material Request", read_only=1, no_copy=1, allow_on_submit=1),
		# ERPNext adds every Accounting Dimension here (hooks: accounting_dimension_doctypes)
		sec("accounting_dimensions_section", "Accounting Dimensions", collapsible=1),
		col("dimension_col_break"),
		sec("filters_section", "Employee Filters", collapsible=1),
		link("department", "Department"),
		link("designation", "Designation"),
		col("cb_filters"),
		link("branch", "Branch"),
		link("gender", "Gender"),
		sec("items_section", "Items"),
		f("summary_html", "HTML", "Summary"),
		f("items", "Table", options="Bulk PPE Assignment Item", reqd=1, allow_on_submit=1),
		ro("total_employees", "Int", no_copy=1),
		ro("total_qty", "Float", "Total Qty", no_copy=1),
		f("remarks", "Small Text"),
		amended_from("Bulk PPE Assignment"),
	],
	autoname="naming_series:",
	is_submittable=1,
	sort_field="posting_date",
)

SERVICE_FIELDS = lambda who, person_label, provider_required=True: [  # noqa: E731
	select(f"{who}_by", ["Internal", "External Service"], reqd=1, default="Internal"),
	link(
		{"cleaned": "cleaner", "repaired": "repairer"}[who],
		"Employee",
		person_label,
		depends_on=f"eval:doc.{who}_by=='Internal'",
	),
	fetched(
		{"cleaned": "cleaner", "repaired": "repairer"}[who] + "_name",
		{"cleaned": "cleaner", "repaired": "repairer"}[who] + ".employee_name",
		label=f"{person_label} Name",
		depends_on=f"eval:doc.{who}_by=='Internal' && doc.{ {'cleaned': 'cleaner', 'repaired': 'repairer'}[who] }",
	),
	link(
		"service_provider",
		"Supplier",
		depends_on=f"eval:doc.{who}_by=='External Service'",
		mandatory_depends_on=f"eval:doc.{who}_by=='External Service'" if provider_required else None,
		description=None if provider_required else "Optional. Procurement can pick the supplier on the Purchase Order; it is filled in from there.",
		allow_on_submit=None if provider_required else 1,
	),
]

doctype(
	"PPE Cleaning",
	[
		naming_series("PPE-CLN-.YYYY.-"),
		link("company", "Company", reqd=1, in_standard_filter=1),
		link("ppe_cleaning_roster", "PPE Cleaning Roster", read_only=1, in_standard_filter=1),
		col("cb1"),
		f("collection_date", "Date", reqd=1, default="Today", in_list_view=1),
		f("expected_return_date", "Date", in_list_view=1),
		select(
			"status",
			["Draft", "Collected", "Cleaning in Progress", "Ready for Return", "Partly Returned to Employees", "Returned to Employees", "Overdue", "Cancelled"],
			default="Draft",
			read_only=1,
			no_copy=1,
			allow_on_submit=1,
			in_standard_filter=1,
			in_list_view=1,
		),
		*SERVICE_FIELDS("cleaned", "Cleaner"),
		sec("filters_section", "Get Employees", collapsible=1, depends_on="eval:doc.docstatus==0"),
		link("department", "Department"),
		link("designation", "Designation"),
		col("cb_filters"),
		link("item_group", "Item Group"),
		link("item_code", "Item", "Item", description="A sized item covers all its sizes"),
		f("get_employees", "Button", "Get Employees"),
		sec("items_section", "Items"),
		f("summary_html", "HTML", "Summary"),
		f("items", "Table", options="PPE Cleaning Item", reqd=1, allow_on_submit=1),
		ro("total_items", "Int", no_copy=1),
		sec("cost_section", "Cost", collapsible=1, depends_on="eval:doc.cleaned_by=='External Service'"),
		f("rate_per_item", "Currency", options="Company:company:default_currency", allow_on_submit=1),
		ro("total_cleaning_cost", "Currency", options="Company:company:default_currency", allow_on_submit=1, no_copy=1),
		col("cb_cost"),
		link("purchase_invoice", "Purchase Invoice", allow_on_submit=1, no_copy=1),
		amended_from("PPE Cleaning"),
	],
	autoname="naming_series:",
	is_submittable=1,
	sort_field="collection_date",
)

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

doctype(
	"PPE Cleaning Roster",
	[
		f("roster_name", "Data", reqd=1, unique=1, description="e.g. Greenhouse Overalls – Weekly"),
		link("company", "Company", reqd=1, in_list_view=1, in_standard_filter=1),
		f("enabled", "Check", default="1", in_list_view=1),
		col("cb1"),
		*SERVICE_FIELDS("cleaned", "Cleaner"),
		f("rate_per_item", "Currency", options="Company:company:default_currency", depends_on="eval:doc.cleaned_by=='External Service'"),
		sec("cycle_section", "Cycle"),
		select("frequency", ["Weekly", "Fortnightly", "Monthly"], reqd=1, default="Weekly", in_list_view=1),
		select("collection_day", WEEKDAYS, reqd=1, default="Monday", in_list_view=1),
		col("cb_cycle"),
		f("turnaround_days", "Int", "Turnaround (Days)", default="2", description="Sets the Expected Return Date"),
		f("create_days_before", "Int", default="1", description="How early the draft appears"),
		col("cb_cycle2"),
		ro("last_collection_date", "Date"),
		ro("next_collection_date", "Date", in_list_view=1),
		sec("lines_section", "Who and What"),
		f("lines", "Table", options="PPE Cleaning Roster Line", reqd=1),
	],
	autoname="field:roster_name",
	title_field="roster_name",
)

doctype(
	"PPE Repair",
	[
		naming_series("PPE-RPR-.YYYY.-"),
		link("employee", "Employee", reqd=1, in_standard_filter=1, search_index=1, description="One PPE Repair per employee, so its cost and any recovery go to them"),
		fetched("employee_name", "employee.employee_name", in_list_view=1, in_global_search=1),
		link("department", "Department", read_only=1, fetch_from="employee.department", in_standard_filter=1),
		link("company", "Company", reqd=1, in_standard_filter=1, fetch_from="employee.company", fetch_if_empty=1),
		col("cb1"),
		f("repair_date", "Date", reqd=1, default="Today", in_list_view=1),
		f("expected_return_date", "Date", in_list_view=1),
		select(
			"status",
			["Draft", "Sent for Repair", "In Repair", "Ready for Return", "Partly Returned", "Returned to Employee", "Overdue", "Cancelled"],
			default="Draft",
			read_only=1,
			no_copy=1,
			allow_on_submit=1,
			in_standard_filter=1,
			in_list_view=1,
		),
		*SERVICE_FIELDS("repaired", "Repairer", provider_required=False),
		# set by Complete Repair (materials issued, cost worked out); the status shows it as Ready for Return
		f("repair_completed", "Check", hidden=1, read_only=1, allow_on_submit=1, no_copy=1),
		sec("items_section", "Items"),
		f("summary_html", "HTML", "Summary"),
		f(
			"items",
			"Table",
			options="PPE Repair Item",
			reqd=1,
			allow_on_submit=1,
			description="Add a row and pick the item, or use Get Items From > Employee's PPE. Only PPE the employee holds can be added; the assignment comes with each item.",
		),
		sec("materials_section", "Materials Used"),
		f("materials", "Table", options="PPE Repair Material", allow_on_submit=1),
		sec("cost_section", "Cost"),
		f("service_rate_per_item", "Currency", "Service Rate per Item", options="Company:company:default_currency", allow_on_submit=1, depends_on="eval:doc.repaired_by=='External Service'"),
		ro("material_cost", "Currency", options="Company:company:default_currency", allow_on_submit=1, no_copy=1),
		ro("service_cost", "Currency", options="Company:company:default_currency", allow_on_submit=1, no_copy=1),
		ro("total_repair_cost", "Currency", options="Company:company:default_currency", allow_on_submit=1, no_copy=1),
		col("cb_cost"),
		link("stock_entry", "Stock Entry", "Materials Stock Entry", read_only=1, allow_on_submit=1, no_copy=1),
		link(
			"service_request",
			"Material Request",
			"Service Request",
			read_only=1,
			allow_on_submit=1,
			no_copy=1,
			depends_on="eval:doc.repaired_by=='External Service'",
			description="Purchase request for the repair service; one request can cover several repairs. The service cost is this repair's line, from the invoice, else the order, else the request.",
		),
		link(
			"purchase_invoice",
			"Purchase Invoice",
			allow_on_submit=1,
			no_copy=1,
			depends_on="eval:doc.repaired_by=='External Service' && !doc.service_request",
			description="Only for an invoice that is for this repair alone",
		),
		# ERPNext adds every Accounting Dimension here (hooks: accounting_dimension_doctypes)
		sec("accounting_dimensions_section", "Accounting Dimensions", collapsible=1),
		col("dimension_col_break"),
		amended_from("PPE Repair"),
	]
	+ charge_fields()
	+ TIMELINE,
	autoname="naming_series:",
	is_submittable=1,
	sort_field="repair_date",
	title_field="employee_name",
	show_title_field_in_link=1,
	search_fields="employee,employee_name,status",
)

doctype(
	"PPE Exit Clearance",
	[
		naming_series("PPE-EXC-.YYYY.-"),
		link("employee", "Employee", reqd=1, in_standard_filter=1, search_index=1),
		fetched("employee_name", "employee.employee_name", in_list_view=1),
		link("company", "Company", fetch_from="employee.company", reqd=1),
		fetched("department", "employee.department", "Link", options="Department", in_standard_filter=1),
		fetched("designation", "employee.designation", "Link", options="Designation"),
		col("cb1"),
		f("relieving_date", "Date", fetch_from="employee.relieving_date", fetch_if_empty=1, in_list_view=1),
		select(
			"status",
			["Draft", "Pending Return", "Partly Returned", "Pending Recovery", "On Hold", "Cleared", "Closed", "Cancelled"],
			default="Draft",
			read_only=1,
			no_copy=1,
			allow_on_submit=1,
			in_standard_filter=1,
			in_list_view=1,
			description="Pending Recovery: some PPE was not returned and is waiting on cost recovery or a write-off. Cleared: everything returned, written off or paid for. Closed: closed without everything returned or paid for.",
		),
		link("employee_separation", "Employee Separation", read_only=1),
		link("received_by", "Employee", "Received By (Store Keeper)", allow_on_submit=1),
		sec("items_section", "Items"),
		f("summary_html", "HTML", "Summary"),
		f("items", "Table", options="PPE Exit Clearance Item", allow_on_submit=1),
		money("amount_to_recover", "Amount to Recover", read_only=1, allow_on_submit=1, no_copy=1, options="Company:company:default_currency"),
		f("on_hold", "Check", hidden=1, read_only=1, allow_on_submit=1, no_copy=1),
		sec("closure_section", "Hold / Closure", depends_on="eval:doc.status=='Closed' || doc.on_hold"),
		ro("hold_reason", "Small Text", allow_on_submit=1, no_copy=1, depends_on="on_hold"),
		ro("close_reason", "Small Text", allow_on_submit=1, no_copy=1, depends_on="eval:doc.status=='Closed'"),
		col("cb_closure"),
		link("closed_by", "User", read_only=1, allow_on_submit=1, no_copy=1),
		ro("closed_on", "Datetime", allow_on_submit=1, no_copy=1),
		amended_from("PPE Exit Clearance"),
	]
	+ charge_fields(final_dues=True)
	+ TIMELINE,
	autoname="naming_series:",
	is_submittable=1,
	title_field="employee_name",
	search_fields="employee_name,status",
)

# ── Audit log: one immutable row per holding event, charge decision or acknowledgement
doctype(
	"PPE Audit Log",
	[
		f("timestamp", "Datetime", reqd=1, read_only=1, in_list_view=1, search_index=1),
		link("user", "User", read_only=1, in_list_view=1, in_standard_filter=1),
		f("event", "Data", read_only=1, in_list_view=1, in_standard_filter=1, search_index=1),
		select("category", ["Holding", "Acknowledgement", "Charge", "Stock", "Approval", "Configuration"], read_only=1, in_standard_filter=1),
		link("company", "Company", read_only=1, in_standard_filter=1),
		col("cb1"),
		link("employee", "Employee", read_only=1, in_standard_filter=1, search_index=1),
		ro("employee_name", "Data", in_list_view=1),
		link("item_code", "Item", read_only=1, in_standard_filter=1),
		ro("qty", "Float", "Qty"),
		ro("amount", "Currency"),
		sec("reference_section", "Reference"),
		link("ppe_assignment", "PPE Assignment", read_only=1, search_index=1, in_standard_filter=1),
		ro("ppe_assignment_item", "Data", "Holding Row", search_index=1),
		ro("from_status", "Data"),
		ro("to_status", "Data", in_list_view=1),
		col("cb2"),
		link("reference_doctype", "DocType", "Reference Type", read_only=1, in_standard_filter=1),
		f("reference_name", "Dynamic Link", "Reference", "reference_doctype", read_only=1, search_index=1, in_standard_filter=1),
		ro("remarks", "Small Text"),
	],
	autoname="autoincrement",
	in_create=1,
	track_changes=0,
	sort_field="timestamp",
	title_field="event",
)


# ── Serial numbers: one record per physical unit, when its number was recorded (optional).
# Made and moved by the system from PPE Issue / opening lines and the PPE documents that
# handle the unit; its own status and history, beside the holding line it belongs to.
UNIT_STATUSES = [
	"In Use",
	"In Cleaning",
	"In Repair",
	"Due for Replacement",
	"Expired",
	"Replaced",
	"Lost",
	"Returned",
	"Returned to Stock",
	"Written Off",
	"Disposed",
	"Consumed",
]

doctype(
	"PPE Serial No Event",
	[
		ro("timestamp", "Datetime", in_list_view=1, columns=2),
		ro("event", "Data", in_list_view=1, columns=2),
		ro("from_status", "Data", columns=1),
		ro("to_status", "Data", in_list_view=1, columns=1),
		link("reference_doctype", "DocType", "Reference Type", read_only=1),
		f("reference_name", "Dynamic Link", "Reference", "reference_doctype", read_only=1, in_list_view=1, columns=2),
		link("employee", "Employee", read_only=1),
		ro("remarks", "Small Text", in_list_view=1, columns=2),
	],
	istable=1,
)

doctype(
	"PPE Serial No",
	[
		ro("serial_no", "Data", "Serial No", reqd=1, in_list_view=1, in_standard_filter=1, search_index=1, bold=1),
		link("item_code", "Item", read_only=1, reqd=1, in_list_view=1, in_standard_filter=1),
		fetched("item_name", "item_code.item_name"),
		select("status", UNIT_STATUSES, read_only=1, in_list_view=1, in_standard_filter=1),
		link("company", "Company", read_only=1),
		col("cb1"),
		link("employee", "Employee", "Held By", read_only=1, in_list_view=1, in_standard_filter=1, search_index=1),
		ro("employee_name", "Data", "Held By (Name)", in_list_view=1),
		link("ppe_assignment", "PPE Assignment", read_only=1, in_standard_filter=1),
		ro("ppe_assignment_item", "Data", "Holding Row", hidden=1, search_index=1),
		ro("issue_date", "Date"),
		ro("expiry_date", "Date"),
		link("issued_by_doctype", "DocType", "Recorded From Type", read_only=1, hidden=1),
		f("issued_by", "Dynamic Link", "Recorded From", "issued_by_doctype", read_only=1),
		sec("history_section", "History"),
		f("history", "Table", "History", "PPE Serial No Event", read_only=1),
	],
	autoname="hash",
	in_create=1,
	title_field="serial_no",
	show_title_field_in_link=1,
	search_fields="item_code,employee_name,status",
	sort_field="modified",
)


# ── Purchase planning: what PPE will be needed up to a date, against what the stores have and
# have on order, so the shortfall can go to purchasing as one Material Request.
PLAN_SOURCES = ["Expiring", "Inspection", "Hiring", "Open Request", "Disposable Usage"]
# Where the plan is: from the Purchase Material Request's % Ordered and % Received, as ERPNext keeps them
PLAN_STATUSES = [
	"Draft",
	"Planned",
	"Requested",
	"Partly Ordered",
	"Ordered",
	"Partly Received",
	"Received",
	"Stopped",
	"Cancelled",
]

doctype(
	"PPE Purchase Plan Item",
	[
		link("item_code", "Item", read_only=1, in_list_view=1, columns=2),
		ro("item_name", "Data", "Item Name", in_list_view=1, columns=2),
		ro("size", "Data", "Size", in_list_view=1, columns=1),
		link("warehouse", "Warehouse", "Store", read_only=1, in_list_view=1, columns=1),
		link("uom", "UOM", "UOM", read_only=1),
		ro(
			"needs_size",
			"Check",
			"Sizes Not Known",
			description="A sized item needed for new hires, with no size history to split it by. Not requested: add the sizes on the Material Request by hand.",
		),
		col("cb_demand"),
		ro("expiring_qty", "Float", "Expiring"),
		ro("inspection_qty", "Float", "Inspection Failures"),
		ro("hiring_qty", "Float", "New Hires"),
		ro("open_request_qty", "Float", "Open Requests"),
		ro("disposable_qty", "Float", "Disposable Usage"),
		ro("total_demand", "Float", "Needed", in_list_view=1, columns=1, bold=1),
		col("cb_supply"),
		ro("actual_qty", "Float", "In Stock"),
		ro("ordered_qty", "Float", "On Order", description="On submitted Purchase Orders, not yet received"),
		ro("requested_qty", "Float", "Requested", description="On Material Requests, not yet ordered"),
		ro("available_qty", "Float", "Available", in_list_view=1, columns=1, description="In stock + on order + requested"),
		ro("safety_qty", "Float", "Safety Stock"),
		ro("shortfall_qty", "Float", "Shortfall", in_list_view=1, columns=1),
		f(
			"purchase_qty",
			"Float",
			"Qty to Buy",
			in_list_view=1,
			columns=1,
			read_only_depends_on="eval:parent.docstatus > 0",
			description="Starts at the shortfall; change it before submitting",
		),
		link("material_request", "Material Request", read_only=1, no_copy=1, allow_on_submit=1),
	],
	istable=1,
)

doctype(
	"PPE Purchase Plan Source",
	[
		select("source", PLAN_SOURCES, read_only=1, in_list_view=1, columns=1),
		link("item_code", "Item", read_only=1, in_list_view=1, columns=2),
		link("warehouse", "Warehouse", "Store", read_only=1, in_list_view=1, columns=1),
		ro("qty", "Float", "Qty", in_list_view=1, columns=1),
		ro("due_date", "Date", "Needed By", in_list_view=1, columns=1),
		col("cb1"),
		link("reference_doctype", "DocType", "Reference Type", read_only=1),
		f("reference_name", "Dynamic Link", "Reference", "reference_doctype", read_only=1, in_list_view=1, columns=2),
		link("employee", "Employee", read_only=1),
		ro("employee_name", "Data", "For", in_list_view=1, columns=1),
		ro("remarks", "Small Text", in_list_view=1, columns=1),
	],
	istable=1,
)

doctype(
	"PPE Purchase Plan",
	[
		naming_series("PPE-PLN-.YYYY.-"),
		link("company", "Company", reqd=1, in_standard_filter=1),
		select(
			"plan_by",
			["Store", "Company"],
			"Plan By",
			reqd=1,
			default="Store",
			in_list_view=1,
			description="Store: each store's needs against its own stock. Company: needs and stock added up across the company's stores, bought into one receiving store.",
		),
		link(
			"warehouse",
			"Warehouse",
			"Store",
			in_standard_filter=1,
			depends_on="eval:doc.plan_by=='Store'",
			description="Plan one store only. Blank: every store, each planned on its own.",
		),
		link(
			"receiving_warehouse",
			"Warehouse",
			"Receive Into",
			depends_on="eval:doc.plan_by=='Company'",
			mandatory_depends_on="eval:doc.plan_by=='Company'",
			description="Where the purchase is delivered. Defaults to the company's Default Issue Warehouse.",
		),
		link(
			"hiring_warehouse",
			"Warehouse",
			"Store for New Hires",
			depends_on="eval:doc.plan_by=='Store' && doc.include_hiring",
			description="New hires have no store yet; their kits are planned here. Defaults to the company's Default Issue Warehouse.",
		),
		col("cb1"),
		f("posting_date", "Date", reqd=1, default="Today", in_list_view=1),
		f("plan_date", "Date", "Plan Up To", reqd=1, in_list_view=1, description="Counts what will be needed from the Posting Date up to this date. Defaults from PPE Settings > Company Defaults > Purchase Planning Months."),
		f("schedule_date", "Date", "Required By", description="Required By on the Material Request. Defaults to the Posting Date."),
		select("status", PLAN_STATUSES, default="Draft", read_only=1, no_copy=1, allow_on_submit=1, in_standard_filter=1, in_list_view=1),
		sec("include_section", "What to Plan For", collapsible=1),
		f("include_expiring", "Check", "Expiring PPE", default="1", description="Holdings that expire by the Plan Up To date, or are already due for replacement"),
		f(
			"include_inspections",
			"Check",
			"Inspection Failures",
			default="1",
			description="Planned inspections due by the Plan Up To date, times the share of past inspections of that item found unfit",
		),
		f(
			"default_unfit_rate",
			"Percent",
			"Default Unfit Rate (%)",
			default="10",
			depends_on="include_inspections",
			description="For items with fewer than 5 past inspections",
		),
		f("include_open_requests", "Check", "Open Requests", default="1", description="PPE Assignments drafted, awaiting approval or approved but not yet issued"),
		col("cb_include"),
		f(
			"include_hiring",
			"Check",
			"New Hires",
			default="1",
			description="Kits for people being hired: Employee Onboarding, Job Offers, Job Openings and Job Requisitions, each person counted once",
		),
		f("include_disposables", "Check", "Disposable Usage", default="1", description="Average monthly issue of disposable PPE, carried forward to the Plan Up To date"),
		f("usage_months", "Int", "Average Over (Months)", default="3", depends_on="include_disposables"),
		f("safety_margin", "Percent", "Safety Margin (%)", description="Added to what is needed, e.g. 10 buys 10% more"),
		sec("items_section", "Items"),
		f("items", "Table", options="PPE Purchase Plan Item", description="Use Calculate to fill or refresh. Only Qty to Buy can be changed."),
		sec("totals_section"),
		ro("total_demand", "Float", "Total Needed", no_copy=1),
		col("cb_totals"),
		ro("total_shortfall", "Float", "Total Shortfall", no_copy=1),
		col("cb_totals_2"),
		ro("total_purchase_qty", "Float", "Total to Buy", no_copy=1),
		link("material_request", "Material Request", "Purchase Request", read_only=1, no_copy=1, allow_on_submit=1),
		f("per_ordered", "Percent", "% Ordered", read_only=1, no_copy=1, allow_on_submit=1, print_hide=1, in_list_view=1, description="Of the Purchase Request, on submitted Purchase Orders"),
		f("per_received", "Percent", "% Received", read_only=1, no_copy=1, allow_on_submit=1, print_hide=1, in_list_view=1, description="Of the Purchase Request, received into the stores"),
		sec("sources_section", "Where the Need Comes From", collapsible=1),
		f("sources", "Table", options="PPE Purchase Plan Source", read_only=1),
		sec("notes_section", "Notes", collapsible=1),
		f("remarks", "Small Text"),
		amended_from("PPE Purchase Plan"),
	]
	+ TIMELINE
	+ [tab("connections_tab", "Connections", show_dashboard=1)],
	autoname="naming_series:",
	is_submittable=1,
	sort_field="posting_date",
)


# ── Employee sizes: one record per employee and size attribute (Shoe Size 42, Overall L).
# Kits turn a sized item into the employee's size from these; sizes picked on requests are
# recorded here. A plain list (not a table on Employee) so HR can import them in bulk.
doctype(
	"PPE Employee Size",
	[
		link("employee", "Employee", reqd=1, in_list_view=1, in_standard_filter=1, search_index=1, set_only_once=1),
		fetched("employee_name", "employee.employee_name", in_list_view=1),
		fetched("department", "employee.department", "Link", options="Department", in_standard_filter=1),
		col("cb1"),
		link(
			"attribute",
			"Item Attribute",
			"Size Type",
			reqd=1,
			in_list_view=1,
			in_standard_filter=1,
			set_only_once=1,
			description="The Item Attribute the PPE comes in sizes by, e.g. Shoe Size",
		),
		f("size", "Data", "Size", reqd=1, in_list_view=1, description="One of the attribute's values, e.g. 42 or XL"),
		ro("updated_on", "Date", "Updated On", in_list_view=1),
		sec("source_section", "Recorded From", collapsible=1),
		link("reference_doctype", "DocType", "Reference Type", read_only=1),
		f("reference_name", "Dynamic Link", "Reference", "reference_doctype", read_only=1, description="The request this size was picked on; blank when entered by hand"),
	],
	autoname="hash",
	title_field="employee_name",
	search_fields="employee_name,attribute,size",
	sort_field="modified",
)


# ── who can do what, on ERPNext / HRMS standard roles ────────────────────────
# Code checks permissions, never role names, so a client can give any role these
# rights in Role Permission Manager. Approval is per request (shared with the PPE
# Approver); charge approval uses PPE Settings > Charge Approver Role.
SM = perm("System Manager", submittable=True)
PERMISSIONS = {
	# Setup: HR runs the programme; the store sees what it needs
	"PPE Settings": [perm("System Manager"), perm("HR Manager"), perm("HR User", "read"), perm("Stock Manager", "read")],
	"PPE Kit": [perm("System Manager"), perm("HR Manager"), perm("HR User", "read"), perm("Stock User", "read")],
	# Sizes: HR keeps them; the store may correct one at the counter
	"PPE Employee Size": [perm("System Manager"), perm("HR Manager"), perm("HR User"), perm("Stock User", "write", delete=0)],
	"PPE Inspection Template": [perm("System Manager"), perm("HR Manager"), perm("HR User", "write", delete=0)],
	"PPE Cleaning Roster": [perm("System Manager"), perm("HR Manager"), perm("HR User", "write", delete=0), perm("Stock User", "read")],
	# Requests: HR raises them; the PPE Approver decides (shared per request); the store issues
	"PPE Assignment": [
		SM,
		perm("HR Manager", submittable=True),
		perm("HR User", "write", delete=0),
		perm("Stock Manager", "read", write=1),
		perm("Stock User", "read", write=1),
	],
	"Bulk PPE Assignment": [SM, perm("HR Manager", submittable=True), perm("HR User", "write", delete=0), perm("Stock User", "read")],
	# Field work
	"PPE Inspection": [SM, perm("HR Manager", submittable=True), perm("HR User", "submit", delete=0), perm("Stock User", "read")],
	"PPE Cleaning": [
		SM,
		perm("HR Manager", submittable=True),
		perm("HR User", "submit", delete=0),
		perm("Stock User", "submit", delete=0),
	],
	"PPE Repair": [
		SM,
		perm("HR Manager", submittable=True),
		perm("HR User", "submit", delete=0),
		perm("Stock User", "read", write=1),
	],
	# Store
	"PPE Disposal": [SM, perm("Stock Manager", submittable=True), perm("Stock User", "submit", delete=0), perm("HR Manager", "read")],
	"PPE Exit Clearance": [
		SM,
		perm("HR Manager", submittable=True),
		perm("HR User", "submit", delete=0),
		perm("Stock User", "read", write=1),
	],
	# Planning: the store and HR plan; purchasing acts on the Material Request
	"PPE Purchase Plan": [
		SM,
		perm("Stock Manager", submittable=True),
		perm("HR Manager", submittable=True),
		perm("Stock User", "write", delete=0),
		perm("HR User", "read"),
		perm("Purchase User", "read"),
	],
	# Kept by the system; everyone who works with PPE can look a unit up
	"PPE Serial No": [
		dict(READ, role="System Manager"),
		dict(READ, role="HR Manager"),
		dict(READ, role="HR User"),
		dict(READ, role="Stock Manager"),
		dict(READ, role="Stock User"),
	],
	# Read-only record
	"PPE Audit Log": [
		dict(READ, role="System Manager"),
		dict(READ, role="HR Manager"),
		dict(READ, role="Auditor"),
	],
}


if __name__ == "__main__":
	for name, fields, kw in ALL_DOCTYPES:
		kw = dict(kw)
		if not kw.get("istable"):
			assert name in PERMISSIONS, f"{name} has no permissions"
			kw["permissions"] = PERMISSIONS[name]
		write_files(name, build(name, fields, kw))
	print(f"Wrote {len(ALL_DOCTYPES)} doctypes")
