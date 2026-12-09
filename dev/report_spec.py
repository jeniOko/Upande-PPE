"""Writes the standard Print Formats, Report JSON/JS stubs, Number Cards and the
PPE workspace. Report .py files are hand-written and never touched here.

Run `python dev/report_spec.py` from the app root.
"""

import json
import os
import re

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULE_DIR = os.path.join(APP_ROOT, "upande_ppe", "ppe_management")
MODULE = "PPE Management"
TS = "2026-10-29 12:00:00.000000"


def snake(name):
	return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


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


def dump(path, data):
	os.makedirs(os.path.dirname(path), exist_ok=True)
	if "modified" in data:
		keep_or_bump_modified(path, data)
	with open(path, "w") as fp:
		json.dump(data, fp, indent=1, sort_keys=True, ensure_ascii=False)
		fp.write("\n")


def touch_init(folder):
	os.makedirs(folder, exist_ok=True)
	for f in (folder, os.path.dirname(folder)):
		init = os.path.join(f, "__init__.py")
		if not os.path.exists(init):
			open(init, "w").close()


# ── reports ──────────────────────────────────────────────────────────────────

BASE_ROLES = ["System Manager", "HR Manager", "HR User"]

# name, ref_doctype, add_total_row, extra roles, extra JS filters (JS source)
REPORTS = [
	(
		"PPE Cost",
		"PPE Assignment",
		1,
		[],
		"""
		{
			fieldname: "group_by",
			label: __("Group By"),
			fieldtype: "Select",
			options: ["Employee", "Designation", "Department", "Item Group", "Item"],
			default: "Department",
		},""",
	),
	(
		"Employee PPE Holdings",
		"PPE Assignment",
		0,
		["Stock User"],
		"""
		{
			fieldname: "status",
			label: __("Holding Status"),
			fieldtype: "MultiSelectList",
			get_data: () =>
				["In Use", "In Cleaning", "In Repair", "Due for Replacement", "Expired", "Replaced", "Lost",
					"Returned", "Returned to Stock", "Written Off", "Disposed", "Consumed"].map((s) => ({ value: s, description: "" })),
			default: ["In Use", "In Cleaning", "In Repair", "Due for Replacement", "Expired"],
		},""",
	),
	("PPE Compliance", "PPE Assignment", 0, [], ""),
	(
		"Replacement Analysis",
		"PPE Assignment",
		1,
		[],
		"""
		{
			fieldname: "group_by",
			label: __("Group By"),
			fieldtype: "Select",
			options: ["Reason", "Reason and Department", "Reason and Item"],
			default: "Reason and Department",
		},""",
	),
	(
		"PPE Inspection Schedule",
		"PPE Inspection",
		0,
		[],
		"""
		{
			fieldname: "check_status",
			label: __("Status"),
			fieldtype: "Select",
			options: ["", "Overdue", "Upcoming", "Later", "Done"],
		},
		{
			fieldname: "inspection_type",
			label: __("Inspection Type"),
			fieldtype: "Select",
			options: ["", "Standard Check", "Scheduled Check"],
		},""",
	),
	("Pending Issues", "PPE Assignment", 1, ["Stock User", "Stock Manager"], ""),
	(
		"PPE Audit Log",
		"PPE Audit Log",
		0,
		["Auditor"],
		"""
		{
			fieldname: "category",
			label: __("Category"),
			fieldtype: "Select",
			options: ["", "Holding", "Acknowledgement", "Charge", "Stock", "Approval", "Configuration"],
		},
		{ fieldname: "event", label: __("Event Contains"), fieldtype: "Data" },
		{ fieldname: "ppe_assignment", label: __("PPE Assignment"), fieldtype: "Link", options: "PPE Assignment" },
		{ fieldname: "reference_doctype", label: __("Reference Type"), fieldtype: "Link", options: "DocType" },
		{
			fieldname: "reference_name",
			label: __("Reference"),
			fieldtype: "Dynamic Link",
			options: "reference_doctype",
			depends_on: "reference_doctype",
		},
		{ fieldname: "user", label: __("By"), fieldtype: "Link", options: "User" },""",
	),
	(
		"Disposal Register",
		"PPE Disposal",
		1,
		["Stock User", "Stock Manager"],
		"""
		{ fieldname: "disposer", label: __("Disposer"), fieldtype: "Link", options: "Supplier" },
		{
			fieldname: "disposal_method",
			label: __("Disposal Method"),
			fieldtype: "Select",
			options: ["", "Incineration", "Landfill", "Recycling", "Return to Supplier", "Other"],
		},""",
	),
	(
		"Cleaning Register",
		"PPE Cleaning",
		0,
		["Stock User"],
		"""
		{
			fieldname: "view",
			label: __("View"),
			fieldtype: "Select",
			options: ["Batches", "Defects"],
			default: "Batches",
			reqd: 1,
		},
		{
			fieldname: "status",
			label: __("Status"),
			fieldtype: "Select",
			options: ["", "Collected", "Cleaning in Progress", "Ready for Return", "Partly Returned to Employees",
				"Returned to Employees", "Overdue", "Cancelled"],
			depends_on: "eval:doc.view=='Batches'",
		},
		{
			fieldname: "defect_responsibility",
			label: __("Responsibility"),
			fieldtype: "Select",
			options: ["", "Pre-existing", "Arose During Cleaning", "Cleared During Cleaning"],
			depends_on: "eval:doc.view=='Defects'",
		},""",
	),
	(
		"Repair Register",
		"PPE Repair",
		1,
		["Stock User"],
		"""
		{
			fieldname: "repair_outcome",
			label: __("Outcome"),
			fieldtype: "Select",
			options: ["", "Repaired", "Beyond Repair"],
		},""",
	),
	(
		"Exit Clearance Status",
		"PPE Exit Clearance",
		1,
		["HR User"],
		"""
		{
			fieldname: "status",
			label: __("Status"),
			fieldtype: "Select",
			options: ["", "Pending Return", "Partly Returned", "Cleared", "Cancelled"],
		},""",
	),
]

COMMON_FILTERS_JS = """		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_months(frappe.datetime.month_start(), -2),
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
		},
		{ fieldname: "department", label: __("Department"), fieldtype: "Link", options: "Department" },
		{ fieldname: "designation", label: __("Designation"), fieldtype: "Link", options: "Designation" },
		{ fieldname: "branch", label: __("Branch"), fieldtype: "Link", options: "Branch" },
		{
			fieldname: "item_group",
			label: __("Item Group"),
			fieldtype: "Autocomplete",
			// PPE item groups only (and the groups under them)
			get_query: () => ({ query: "upande_ppe.ppe_management.utils.ppe_filter_options", params: { kind: "item_group" } }),
		},
		{
			fieldname: "item_code",
			label: __("Item"),
			fieldtype: "Autocomplete",
			// PPE items only; a sized item also covers its sizes
			get_query: () => ({ query: "upande_ppe.ppe_management.utils.ppe_filter_options", params: { kind: "item" } }),
		},
		{ fieldname: "employee", label: __("Employee"), fieldtype: "Link", options: "Employee" },"""

FORMATTER_JS = """
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (data && ["holding_status", "status", "issue", "row_status", "outcome"].includes(column.fieldname) && data[column.fieldname]) {
			const colors = Object.assign({}, upande_ppe.HOLDING_COLORS, {
				Missing: "red", Unacknowledged: "orange", Overdue: "red", Done: "green", Pending: "blue",
				Skipped: "gray", "Fit for Use": "green", "Fit – Monitor": "orange", "Unfit – Replace": "red",
			});
			const c = colors[data[column.fieldname]];
			if (c) value = upande_ppe.pill(data[column.fieldname], c);
		}
		return value;
	},"""


def report_js(name, extra):
	return f"""// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.query_reports["{name}"] = {{
	filters: [
{COMMON_FILTERS_JS}{extra}
	],{FORMATTER_JS}
}};
"""


def write_reports():
	for name, ref, total, extra_roles, extra_js in REPORTS:
		folder = os.path.join(MODULE_DIR, "report", snake(name))
		touch_init(folder)
		roles = BASE_ROLES + extra_roles
		dump(
			os.path.join(folder, f"{snake(name)}.json"),
			{
				"add_total_row": total,
				"add_translate_data": 0,
				"columns": [],
				"creation": TS,
				"disabled": 0,
				"docstatus": 0,
				"doctype": "Report",
				"filters": [],
				"idx": 0,
				"is_standard": "Yes",
				"letter_head": "",
				"modified": TS,
				"modified_by": "Administrator",
				"module": MODULE,
				"name": name,
				"owner": "Administrator",
				"prepared_report": 0,
				"ref_doctype": ref,
				"report_name": name,
				"report_type": "Script Report",
				"roles": [{"role": r} for r in roles],
				"timeout": 0,
			},
		)
		js = report_js(name, extra_js)
		with open(os.path.join(folder, f"{snake(name)}.js"), "w") as fp:
			fp.write(js)


# ── number cards ─────────────────────────────────────────────────────────────

NUMBER_CARDS = [
	(
		"Active PPE Assignments",
		"PPE Assignment",
		[
			["PPE Assignment", "docstatus", "=", "1"],
			["PPE Assignment", "status", "in", ["Issued", "Partly Issued"]],
		],
		None,
		"Green",
	),
	(
		"Pending PPE Approvals",
		"PPE Assignment",
		[["PPE Assignment", "status", "=", "Pending Approval"]],
		None,
		"Orange",
	),
	(
		"Overdue PPE Inspections",
		"PPE Inspection",
		[["PPE Inspection", "docstatus", "=", "0"]],
		[["PPE Inspection", "scheduled_date", "<", "frappe.datetime.get_today()"]],
		"Red",
	),
	(
		"Pending PPE Acknowledgements",
		"PPE Assignment",
		[
			["PPE Assignment", "docstatus", "=", "1"],
			["PPE Assignment", "acknowledgement_status", "=", "Pending"],
		],
		None,
		"Orange",
	),
	(
		"Open Exit Clearances",
		"PPE Exit Clearance",
		[["PPE Exit Clearance", "status", "in", ["Pending Return", "Partly Returned"]]],
		None,
		"Blue",
	),
]


def write_number_cards():
	for label, doctype, filters, dynamic, color in NUMBER_CARDS:
		folder = os.path.join(MODULE_DIR, "number_card", snake(label))
		touch_init(folder)
		dump(
			os.path.join(folder, f"{snake(label)}.json"),
			{
				"color": color,
				"creation": TS,
				"docstatus": 0,
				"doctype": "Number Card",
				"document_type": doctype,
				"dynamic_filters_json": json.dumps(dynamic) if dynamic else "[]",
				"filters_json": json.dumps(filters),
				"function": "Count",
				"idx": 0,
				"is_public": 1,
				"is_standard": 1,
				"label": label,
				"modified": TS,
				"modified_by": "Administrator",
				"module": MODULE,
				"name": label,
				"owner": "Administrator",
				"show_percentage_stats": 0,
				"stats_time_interval": "Monthly",
				"type": "Document Type",
			},
		)


# ── workspace ────────────────────────────────────────────────────────────────

# Sidebar follows the PPE lifecycle. Bulk PPE Assignment stays on the landing page only.
SIDEBAR_LIFECYCLE = [
	"PPE Assignment",
	"PPE Inspection",
	"PPE Cleaning",
	"PPE Repair",
	"PPE Disposal",
	"PPE Exit Clearance",
]

REPORTS_BY_LIFECYCLE = [
	"Pending Issues",
	"Employee PPE Holdings",
	"PPE Compliance",
	"PPE Inspection Schedule",
	"Cleaning Register",
	"Repair Register",
	"Replacement Analysis",
	"Disposal Register",
	"Exit Clearance Status",
	"PPE Cost",
	"PPE Audit Log",
]
assert sorted(REPORTS_BY_LIFECYCLE) == sorted(r[0] for r in REPORTS), "every report must be placed"


CARDS = [
	("Setup", "DocType", ["PPE Settings", "PPE Kit", "PPE Inspection Template", "PPE Cleaning Roster"]),
	(
		"Transactions",
		"DocType",
		[
			"PPE Assignment",
			"Bulk PPE Assignment",
			"PPE Inspection",
			"PPE Cleaning",
			"PPE Repair",
			"PPE Disposal",
			"PPE Exit Clearance",
		],
	),
	("Reports", "Report", REPORTS_BY_LIFECYCLE),
]



def write_workspace():
	block = 0

	def bid():
		nonlocal block
		block += 1
		return f"ppeblk{block:04d}"

	# The live home block (KPIs, lifecycle, attention, activity) replaces number cards and shortcuts
	content = [{"id": bid(), "type": "custom_block", "data": {"custom_block_name": "PPE Home", "col": 12}}]
	content.append({"id": bid(), "type": "spacer", "data": {"col": 12}})
	content.append(
		{
			"id": bid(),
			"type": "header",
			"data": {"text": '<span class="h4"><b>Browse</b></span>', "col": 12},
		}
	)
	content += [{"id": bid(), "type": "card", "data": {"card_name": c[0], "col": 3}} for c in CARDS]

	links = []
	for label, link_type, items in CARDS:
		links.append(
			{
				"hidden": 0,
				"is_query_report": 0,
				"label": label,
				"link_count": len(items),
				"onboard": 0,
				"type": "Card Break",
			}
		)
		for item in items:
			target, ltype = item if isinstance(item, tuple) else (item, link_type)
			links.append(
				{
					"hidden": 0,
					"is_query_report": 1 if ltype == "Report" else 0,
					"label": target,
					"link_count": 0,
					"link_to": target,
					"link_type": ltype,
					"onboard": 0,
					"type": "Link",
				}
			)

	write_sidebar()

	folder = os.path.join(MODULE_DIR, "workspace", "ppe")
	os.makedirs(folder, exist_ok=True)
	dump(
		os.path.join(folder, "ppe.json"),
		{
			"app": "upande_ppe",
			"charts": [],
			"content": json.dumps(content),
			"creation": TS,
			"custom_blocks": [{"custom_block_name": "PPE Home", "label": "PPE Home"}],
			"docstatus": 0,
			"doctype": "Workspace",
			"for_user": "",
			"hide_custom": 0,
			"icon": "hard-hat",
			"idx": 0,
			"is_hidden": 0,
			"label": "PPE",
			"links": links,
			"modified": TS,
			"modified_by": "Administrator",
			"module": MODULE,
			"name": "PPE",
			"number_cards": [],
			"owner": "Administrator",
			"parent_page": "",
			"public": 1,
			"quick_lists": [],
			"restrict_to_domain": "",
			"roles": [],
			"sequence_id": 16.0,
			"shortcuts": [],
			"standard": 1,
			"title": "PPE",
			"type": "Workspace",
		},
	)


def write_sidebar():
	"""Frappe 16.54+ reads the module sidebar from a Sidebar record, not the workspace.

	Items are plain links; PPE CSS hides only the "list" placeholder Frappe gives an item
	with no icon, so any icon set here renders. Setup and Reports are collapsible
	dropdowns; PPE Settings stands alone at the bottom with its own icon.
	"""

	def item(label, link_to=None, link_type="DocType", child=0, section=False, icon=""):
		return {
			"added": 0,
			"child": child,
			"collapsible": 1 if section else 0,
			"hidden": 0,
			"icon": icon,
			"indent": 1 if section else 0,
			"is_default_module": 0,
			"keep_closed": 1 if section else 0,
			"label": label,
			"link_to": link_to,
			"link_type": link_type,
			"open_in_new_tab": 0,
			"show_arrow": 0,
			"type": "Section Break" if section else "Link",
		}

	items = [item("Home", "PPE", "Workspace")]
	items += [item(dt, dt) for dt in SIDEBAR_LIFECYCLE]
	items.append(item("Reports", section=True))
	items += [item(r, r, "Report", child=1) for r in REPORTS_BY_LIFECYCLE]
	items.append(item("Setup", section=True))
	items += [item(dt, dt, child=1) for dt in ("PPE Kit", "PPE Inspection Template", "PPE Cleaning Roster")]
	items.append(item("PPE Settings", "PPE Settings", icon="settings"))

	folder = os.path.join(MODULE_DIR, "sidebar", "ppe_management")
	os.makedirs(folder, exist_ok=True)
	dump(
		os.path.join(folder, "ppe_management.json"),
		{
			"app": "upande_ppe",
			"creation": TS,
			"docstatus": 0,
			"doctype": "Sidebar",
			"header_icon": "hard-hat",
			"idx": 0,
			"items": items,
			"modified": TS,
			"modified_by": "Administrator",
			"module": MODULE,
			"name": MODULE,
			"owner": "Administrator",
			"standard": 1,
			"title": MODULE,
		},
	)


if __name__ == "__main__":
	write_reports()
	write_number_cards()
	write_workspace()
	print("Wrote print formats, reports, number cards and workspace")
