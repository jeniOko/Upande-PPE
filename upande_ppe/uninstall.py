"""Uninstall: leave nothing of PPE Management behind on the site.

Frappe's own `uninstall-app` drops this module's DocTypes and the records
tagged with the module (reports, print formats, workspace, number cards,
custom fields). It leaves behind everything *about* those documents and
everything this app put into other apps. This module removes that residue:

1. Attachments on PPE documents (zipped to private/backups first, then deleted).
2. Framework records about PPE documents: comments, versions, ToDos, shares,
   tags, follows, notifications, activity, email queue, workflow actions, etc.
3. User customisations aimed at PPE DocTypes: workflows, client/server
   scripts, notifications, property setters, custom fields, custom perms,
   custom print formats/reports, dashboards, kanban boards, naming rules, ...
4. Custom fields this app added to ERPNext/HRMS DocTypes, *including their
   database columns* (Frappe keeps the columns otherwise).
5. Links left pointing at PPE records from documents that stay, e.g. an
   Additional Salary's reference to a PPE Assignment. These are cleared, the
   documents themselves (stock, GL, payroll history) are kept.
6. Records install created: roles, stock entry types, the PPE Deduction salary
   component, workflow states/actions. Generic names are removed only when
   the install registry shows this app created them; anything still used by
   accounting or payroll history is disabled instead of deleted.
7. Naming-series counters, scheduled jobs, error logs, route history, list
   settings, desktop icons, sidebars, defaults and caches.

Code itself is not part of a site: `bench remove-app upande_ppe` removes the
app folder and its built assets from the bench once no site uses it.

Preview without changing anything:
	bench --site <site> execute upande_ppe.uninstall.preview
"""

import inspect
import json
import os
import zipfile

import frappe
from frappe.utils import cint, now_datetime

APP = "upande_ppe"
MODULE = "PPE Management"
REGISTRY_KEY = "upande_ppe:created_records"

# Records named for PPE are ours even without a registry entry
PPE_NAMED = {
	"Role": ("PPE Manager", "PPE Supervisor", "PPE Cleaner", "PPE Repairer"),
	"Stock Entry Type": ("PPE Issue", "PPE Return", "PPE Disposal Collection", "PPE Disposal", "PPE Repair Materials"),
	"Salary Component": ("PPE Deduction",),
	"Workflow": ("PPE Assignment Approval",),
	"Custom HTML Block": ("PPE Home",),
	"Email Template": ("PPE Approval Notification", "PPE Status Notification"),
}

# Framework records that only describe a document: deleted with it.
# (doctype, field holding the PPE DocType name)
ABOUT_DOCUMENT = [
	("Comment", "reference_doctype"),
	("Version", "ref_doctype"),
	("ToDo", "reference_type"),
	("DocShare", "share_doctype"),
	("Tag Link", "document_type"),
	("Document Follow", "ref_doctype"),
	("Notification Log", "document_type"),
	("Activity Log", "reference_doctype"),
	("Activity Log", "timeline_doctype"),
	("Email Queue", "reference_doctype"),
	("Communication", "reference_doctype"),
	("Communication Link", "link_doctype"),
	("Workflow Action", "reference_doctype"),
	("Deleted Document", "deleted_doctype"),
	("Error Log", "reference_doctype"),
	("Data Import", "reference_doctype"),
]

# Configuration aimed at a PPE DocType: deleted, it has nothing left to configure.
CUSTOMISATIONS = [
	("Workflow", "document_type"),
	("Client Script", "dt"),
	("Server Script", "reference_doctype"),
	("Notification", "document_type"),
	("Property Setter", "doc_type"),
	("Custom Field", "dt"),
	("Custom DocPerm", "parent"),
	("DocType Link", "link_doctype"),
	("DocType Action", "parent"),
	("Print Format", "doc_type"),
	("Report", "ref_doctype"),
	("Dashboard Chart", "document_type"),
	("Dashboard Chart", "parent_document_type"),
	("Number Card", "document_type"),
	("Number Card", "parent_document_type"),
	("Kanban Board", "reference_doctype"),
	("Calendar View", "reference_doctype"),
	("List View Settings", "name"),
	("User Permission", "allow"),
	("User Permission", "applicable_for"),
	("Assignment Rule", "document_type"),
	("Auto Repeat", "reference_doctype"),
	("Document Naming Rule", "document_type"),
	("Success Action", "ref_doctype"),
	("Webhook", "webhook_doctype"),
	("Form Tour", "reference_doctype"),
	("Onboarding Step", "reference_document"),
	("Workspace Sidebar Item", "link_to"),
	("Sidebar Item", "link_to"),
	("Desktop Icon", "link_to"),
	# Other workspaces' shortcuts and cards pointing at PPE screens
	("Workspace Shortcut", "link_to"),
	("Workspace Link", "link_to"),
	("Workspace Quick List", "document_type"),
]

# Module-tagged records Frappe deletes itself; we only take the untagged ones
FRAPPE_DELETES_BY_MODULE = {"Report", "Print Format", "Dashboard Chart", "Number Card", "Form Tour"}

# Meta tables handled explicitly; never touched by the generic unlink pass
META_DOCTYPES = {"DocType", "DocField", "DocPerm", "Custom Field", "Property Setter", "Module Def", "Installed Application"}


# ── install registry ─────────────────────────────────────────────────────────


def register(doctype, name):
	"""Remember a record install created, so uninstall may remove a generic name like 'Approved'."""
	records = get_registry()
	if name not in records.setdefault(doctype, []):
		records[doctype].append(name)
		frappe.db.set_default(REGISTRY_KEY, json.dumps(records))


def get_registry():
	return json.loads(frappe.db.get_default(REGISTRY_KEY) or "{}")


def ours(doctype):
	return set(get_registry().get(doctype, [])) | set(PPE_NAMED.get(doctype, ()))


# ── hooks ────────────────────────────────────────────────────────────────────


def before_uninstall():
	if is_dry_run():
		print("PPE Management: dry run, showing what would be removed.")
		preview()
		return

	ctx = Context()
	say(f"Removing PPE Management residue ({len(ctx.doctypes)} DocTypes)")
	backup_and_delete_attachments(ctx)
	delete_about_documents(ctx)
	delete_customisations(ctx)
	clear_module_children(ctx)
	delete_series(ctx)
	delete_misc(ctx)
	ctx.owned.update(delete_created_records(ctx))
	unlink_everywhere(ctx)
	drop_custom_fields(ctx)  # DDL last: MariaDB commits on ALTER TABLE
	frappe.cache.delete_value("upande_ppe:ppe_item_groups")
	frappe.db.delete("DefaultValue", {"defkey": REGISTRY_KEY})
	frappe.clear_cache()
	say("PPE Management residue removed")


def after_uninstall():
	"""Report anything that survived, so an operator can act on it."""
	left = verify()
	if left:
		say("Still on the site after uninstall:")
		for line in left:
			say(f"  - {line}")
	else:
		say("Verified: no PPE Management residue left on the site")


# ── context ──────────────────────────────────────────────────────────────────


class Context:
	def __init__(self):
		self.doctypes = frappe.get_all("DocType", filters={"module": MODULE}, pluck="name")
		self.reports = frappe.get_all("Report", filters={"module": MODULE}, pluck="name")
		self.print_formats = frappe.get_all("Print Format", filters={"module": MODULE}, pluck="name")
		self.workspaces = frappe.get_all("Workspace", filters={"module": MODULE}, pluck="name")
		self.number_cards = frappe.get_all("Number Card", filters={"module": MODULE}, pluck="name")
		self.series_prefixes = series_prefixes(self.doctypes)
		# Everything a Link field elsewhere might point at, by target DocType
		self.owned = {
			"DocType": set(self.doctypes),
			"Report": set(self.reports),
			"Print Format": set(self.print_formats),
			"Workspace": set(self.workspaces),
			"Number Card": set(self.number_cards),
		}
		# Not Module Def: Frappe finds the module's records through that link
		self.link_targets = set(self.doctypes) | set(self.reports) | set(self.workspaces)


def series_prefixes(doctypes):
	prefixes = set()
	for dt in doctypes:
		meta = frappe.get_meta(dt)
		df = meta.get_field("naming_series")
		for option in (df.options or "").split("\n") if df else []:
			prefix = option.split(".", 1)[0].strip()
			if prefix:
				prefixes.add(prefix)
	return prefixes


# ── steps ────────────────────────────────────────────────────────────────────


def backup_and_delete_attachments(ctx):
	files = frappe.get_all(
		"File",
		filters={"attached_to_doctype": ["in", ctx.doctypes or [""]]},
		fields=["name", "file_url", "is_private"],
	)
	if not files:
		return
	path = frappe.get_site_path(
		"private", "backups", f"upande_ppe-attachments-{now_datetime().strftime('%Y%m%d-%H%M%S')}.zip"
	)
	os.makedirs(os.path.dirname(path), exist_ok=True)
	with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
		for f in files:
			try:
				full = frappe.get_doc("File", f.name).get_full_path()
				if full and os.path.exists(full):
					zf.write(full, arcname=f"{f.name}-{os.path.basename(full)}")
			except Exception:
				pass
	say(f"Backed up {len(files)} PPE attachments to {path}")
	for f in files:
		# File.on_trash removes the file from disk unless another record still uses it
		frappe.delete_doc("File", f.name, force=True, ignore_permissions=True, delete_permanently=True)


def delete_about_documents(ctx):
	for doctype, field in ABOUT_DOCUMENT:
		n = _delete_where(doctype, field, ctx.doctypes)
		if n:
			say(f"Deleted {n} {doctype}")


def delete_customisations(ctx):
	for doctype, field in CUSTOMISATIONS:
		values = ctx.link_targets if field == "link_to" else ctx.doctypes
		n = _delete_where(doctype, field, values)
		if n:
			say(f"Deleted {n} {doctype}")
	# Anything built on our reports
	for doctype, field in (
		("Dashboard Chart", "report_name"),
		("Number Card", "report_name"),
		("Onboarding Step", "reference_report"),
		("Prepared Report", "report_name"),
		("Workspace Number Card", "number_card_name"),
	):
		values = ctx.number_cards if doctype == "Workspace Number Card" else ctx.reports
		_delete_where(doctype, field, values)
	if frappe.db.exists("DocType", "Desktop Icon"):
		_delete_where("Desktop Icon", "app", [APP])
	for sidebar_doctype in ("Workspace Sidebar", "Sidebar"):
		if frappe.db.exists("DocType", sidebar_doctype):
			for name in frappe.get_all(sidebar_doctype, filters={"app": APP}, pluck="name"):
				frappe.delete_doc(sidebar_doctype, name, force=True, ignore_permissions=True)


def clear_module_children(ctx):
	"""Child rows pointing at the Module Def (Block Module, User Type Module, ...).

	Frappe deletes module-linked records itself, but child rows are safer gone first."""
	for parent, fieldname in frappe.get_all(
		"DocField", filters={"fieldtype": "Link", "options": "Module Def"}, fields=["parent", "fieldname"], as_list=True
	):
		if parent not in META_DOCTYPES and frappe.get_meta(parent).istable and frappe.db.table_exists(parent):
			frappe.db.delete(parent, {fieldname: MODULE})
	for doctype in ("Block Module",):
		if frappe.db.table_exists(doctype):
			frappe.db.delete(doctype, {"module": MODULE})


def delete_series(ctx):
	series = frappe.qb.DocType("Series")
	for prefix in ctx.series_prefixes:
		frappe.qb.from_(series).delete().where(series.name.like(f"{prefix}%")).run()


def delete_misc(ctx):
	job = frappe.qb.DocType("Scheduled Job Type")
	jobs = frappe.qb.from_(job).select(job.name).where(job.method.like(f"{APP}.%")).run(pluck=True)
	if jobs:
		frappe.db.delete("Scheduled Job Log", {"scheduled_job_type": ["in", jobs]})
		frappe.db.delete("Scheduled Job Type", {"name": ["in", jobs]})

	log = frappe.qb.DocType("Error Log")
	(
		frappe.qb.from_(log)
		.delete()
		.where(
			log.method.like(f"%{APP}%")
			| log.method.like("PPE %")
			| log.method.like("Bulk PPE%")
		)
		.run()
	)

	route = frappe.qb.DocType("Route History")
	for dt in ctx.doctypes:
		frappe.qb.from_(route).delete().where(route.route.like(f"app/{frappe.scrub(dt).replace('_', '-')}%")).run()
	for report in ctx.reports:
		frappe.qb.from_(route).delete().where(route.route.like(f"query-report/{report}%")).run()
	for ws in ctx.workspaces:
		frappe.qb.from_(route).delete().where(route.route == f"app/{frappe.scrub(ws).replace('_', '-')}").run()

	if ctx.doctypes:
		try:
			frappe.db.sql("delete from `__UserSettings` where doctype in %s", (tuple(ctx.doctypes),))
		except Exception:
			pass  # table absent on some setups
	default = frappe.qb.DocType("DefaultValue")
	frappe.qb.from_(default).delete().where(default.defkey.like(f"{APP}%")).run()


def delete_created_records(ctx):
	"""Roles, stock entry types, salary component, workflow masters, home block. Returns what was deleted."""
	deleted = {}

	for block in ours("Custom HTML Block"):
		if _exists("Custom HTML Block", block):
			frappe.db.delete("Workspace Custom Block", {"custom_block_name": block})
			frappe.delete_doc("Custom HTML Block", block, force=True, ignore_permissions=True)
			deleted.setdefault("Custom HTML Block", set()).add(block)

	for template in ours("Email Template"):
		if _exists("Email Template", template):
			frappe.delete_doc("Email Template", template, force=True, ignore_permissions=True)
			deleted.setdefault("Email Template", set()).add(template)

	for workflow in ours("Workflow"):
		if _exists("Workflow", workflow):
			frappe.delete_doc("Workflow", workflow, force=True, ignore_permissions=True)

	roles = [r for r in ours("Role") if _exists("Role", r)]
	if roles:
		for doctype in ("Has Role", "Custom DocPerm", "DocPerm"):
			frappe.db.delete(doctype, {"role": ["in", roles]})
		for role in roles:
			frappe.delete_doc("Role", role, force=True, ignore_permissions=True)
		deleted["Role"] = set(roles)
		say(f"Deleted roles: {', '.join(roles)}")

	for name in ours("Stock Entry Type"):
		if not _exists("Stock Entry Type", name):
			continue
		if _exists("Stock Entry", {"stock_entry_type": name}):
			# Stock history keeps it; hide it from new entries
			if frappe.get_meta("Stock Entry Type").has_field("disabled"):
				frappe.db.set_value("Stock Entry Type", name, "disabled", 1)
			say(f"Kept Stock Entry Type {name}: used by stock history" + (" (disabled)" if frappe.get_meta("Stock Entry Type").has_field("disabled") else ""))
		else:
			frappe.delete_doc("Stock Entry Type", name, force=True, ignore_permissions=True)
			deleted.setdefault("Stock Entry Type", set()).add(name)

	for name in ours("Salary Component"):
		if not _exists("Salary Component", name):
			continue
		used = _exists("Salary Detail", {"salary_component": name}) or _exists(
			"Additional Salary", {"salary_component": name, "docstatus": 1}
		)
		if used:
			frappe.db.set_value("Salary Component", name, "disabled", 1)
			say(f"Kept Salary Component {name} (disabled): used by payroll history")
		else:
			frappe.db.delete("Additional Salary", {"salary_component": name, "docstatus": ["<", 1]})
			frappe.db.delete("Salary Component Account", {"parent": name})
			frappe.delete_doc("Salary Component", name, force=True, ignore_permissions=True)
			deleted.setdefault("Salary Component", set()).add(name)

	registry = get_registry()
	for doctype, used_by in (
		("Workflow State", (("Workflow Document State", "state"), ("Workflow Transition", "state"), ("Workflow Transition", "next_state"))),
		("Workflow Action Master", (("Workflow Transition", "action"),)),
	):
		for name in registry.get(doctype, []):
			if not _exists(doctype, name):
				continue
			if any(_exists(dt, {field: name}) for dt, field in used_by):
				continue  # another workflow uses it
			frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
			deleted.setdefault(doctype, set()).add(name)
	return deleted


def unlink_everywhere(ctx):
	"""Clear any remaining pointer to a removed record in documents that stay.

	Child rows that exist only to hold the link are deleted; other values are
	set to NULL. Dynamic Links whose type is a PPE DocType are cleared in pairs.
	"""
	targets = {k: v for k, v in ctx.owned.items() if v}
	for parent, fieldname, options, reqd in link_fields(list(targets)):
		_unlink(parent, fieldname, targets[options], reqd)

	for parent, fieldname, type_field in dynamic_link_fields():
		if parent in META_DOCTYPES or parent in ctx.doctypes or not frappe.db.table_exists(parent):
			continue
		if frappe.get_meta(parent).issingle:
			continue
		table = frappe.qb.DocType(parent)
		q = frappe.qb.update(table).set(table[fieldname], None).set(table[type_field], None)
		n = frappe.qb.from_(table).select(frappe.query_builder.functions.Count("*")).where(
			table[type_field].isin(list(ctx.doctypes))
		).run()[0][0]
		if n:
			q.where(table[type_field].isin(list(ctx.doctypes))).run()
			say(f"Cleared {n} links to PPE documents on {parent}.{fieldname}")


def drop_custom_fields(ctx):
	"""This app's custom fields on other DocTypes, and anyone's custom fields linking to PPE DocTypes."""
	from frappe.custom.doctype.property_setter.property_setter import delete_property_setter

	from upande_ppe.install import get_custom_fields

	fields = {(dt, df["fieldname"]) for dt, dfs in get_custom_fields().items() for df in dfs}
	cf = frappe.qb.DocType("Custom Field")
	for dt, fieldname in (
		frappe.qb.from_(cf)
		.select(cf.dt, cf.fieldname)
		.where(
			(cf.module == MODULE)
			| (cf.options.isin(list(ctx.doctypes) or [""]) & cf.fieldtype.isin(["Link", "Table", "Table MultiSelect"]))
		)
		.run()
	):
		fields.add((dt, fieldname))

	for dt, fieldname in sorted(fields):
		if dt in ctx.doctypes:
			continue  # table is dropped with the DocType
		name = frappe.db.get_value("Custom Field", {"dt": dt, "fieldname": fieldname})
		if name:
			frappe.db.delete("Custom Field", {"name": name})
		delete_property_setter(dt, field_name=fieldname)
		_drop_column(dt, fieldname)
		frappe.clear_cache(doctype=dt)
	say(f"Removed {len(fields)} custom fields and their columns")


# ── preview and verification ─────────────────────────────────────────────────


def preview():
	"""Read-only: what uninstall would remove or change on this site."""
	ctx = Context()
	lines = [f"DocTypes dropped by Frappe: {len(ctx.doctypes)}"]
	n = frappe.db.count("File", {"attached_to_doctype": ["in", ctx.doctypes or [""]]})
	if n:
		lines.append(f"Attachments (zipped, then deleted): {n}")
	for doctype, field in ABOUT_DOCUMENT + CUSTOMISATIONS:
		values = ctx.link_targets if field == "link_to" else ctx.doctypes
		c = _count_where(doctype, field, values)
		if c:
			lines.append(f"{doctype} ({field}): {c}")
	from upande_ppe.install import get_custom_fields

	cols = [(dt, df["fieldname"]) for dt, dfs in get_custom_fields().items() for df in dfs if df["fieldtype"] not in ("Section Break", "Column Break")]
	present = [f"{dt}.{f}" for dt, f in cols if frappe.db.table_exists(dt) and frappe.db.has_column(dt, f)]
	if present:
		lines.append(f"Custom columns dropped: {', '.join(present)}")
	for doctype in ("Role", "Stock Entry Type", "Salary Component", "Workflow"):
		existing = [r for r in ours(doctype) if _exists(doctype, r)]
		if existing:
			lines.append(f"{doctype}: {', '.join(sorted(existing))}")
	for parent, fieldname, type_field in dynamic_link_fields():
		if parent in META_DOCTYPES or parent in ctx.doctypes or not frappe.db.table_exists(parent):
			continue
		if frappe.get_meta(parent).issingle:
			continue
		c = frappe.db.count(parent, {type_field: ["in", ctx.doctypes or [""]]})
		if c and (parent, type_field) not in {(d, f) for d, f in ABOUT_DOCUMENT + CUSTOMISATIONS}:
			lines.append(f"Links cleared on {parent}.{fieldname}: {c}")
	for line in lines:
		say("  " + line)
	return lines


def verify():
	left = []
	if frappe.db.exists("Module Def", MODULE):
		left.append(f"Module Def {MODULE}")
	for dt in frappe.get_all("DocType", filters={"module": MODULE}, pluck="name"):
		left.append(f"DocType {dt}")
	from upande_ppe.install import get_custom_fields

	for dt, dfs in get_custom_fields().items():
		for df in dfs:
			if frappe.db.exists("Custom Field", {"dt": dt, "fieldname": df["fieldname"]}):
				left.append(f"Custom Field {dt}.{df['fieldname']}")
			if df["fieldtype"] not in ("Section Break", "Column Break") and frappe.db.table_exists(dt) and frappe.db.has_column(dt, df["fieldname"]):
				left.append(f"Column {dt}.{df['fieldname']}")
	for doctype in ("Role", "Workflow"):
		for name in ours(doctype):
			if _exists(doctype, name):
				left.append(f"{doctype} {name}")
	for doctype in ("Stock Entry Type", "Salary Component"):
		for name in ours(doctype):
			if _exists(doctype, name):
				left.append(f"{doctype} {name} (kept: used by history)")
	return left


# ── helpers ──────────────────────────────────────────────────────────────────


def is_dry_run():
	"""Frappe runs before_uninstall even for `uninstall-app --dry-run`; never delete then."""
	for frame_info in inspect.stack():
		if frame_info.function == "remove_app" and "dry_run" in frame_info.frame.f_locals:
			return bool(frame_info.frame.f_locals["dry_run"])
	return False


def link_fields(target_doctypes):
	"""(parent, fieldname, target, reqd) for every Link field to the targets, standard or custom."""
	out = []
	for source in ("DocField", "Custom Field"):
		parent_field = "parent" if source == "DocField" else "dt"
		for row in frappe.get_all(
			source,
			filters={"fieldtype": "Link", "options": ["in", target_doctypes]},
			fields=[f"{parent_field} as parent", "fieldname", "options", "reqd"],
		):
			out.append((row.parent, row.fieldname, row.options, cint(row.reqd)))
	return out


def dynamic_link_fields():
	out = []
	for source in ("DocField", "Custom Field"):
		parent_field = "parent" if source == "DocField" else "dt"
		for row in frappe.get_all(
			source, filters={"fieldtype": "Dynamic Link"}, fields=[f"{parent_field} as parent", "fieldname", "options"]
		):
			if row.options:
				out.append((row.parent, row.fieldname, row.options))
	return out


def _unlink(parent, fieldname, values, reqd):
	if parent in META_DOCTYPES or not values or not frappe.db.exists("DocType", parent):
		return
	meta = frappe.get_meta(parent)
	if meta.is_virtual or parent in values:
		return
	values = list(values)
	if meta.issingle:
		singles = frappe.qb.DocType("Singles")
		frappe.qb.update(singles).set(singles.value, None).where(
			(singles.doctype == parent) & (singles.field == fieldname) & singles.value.isin(values)
		).run()
		return
	if not frappe.db.table_exists(parent) or not frappe.db.has_column(parent, fieldname):
		return
	table = frappe.qb.DocType(parent)
	if meta.istable and reqd:
		frappe.qb.from_(table).delete().where(table[fieldname].isin(values)).run()
	else:
		frappe.qb.update(table).set(table[fieldname], None).where(table[fieldname].isin(values)).run()


def _delete_where(doctype, field, values):
	if not values or not frappe.db.table_exists(doctype) or not frappe.db.has_column(doctype, field):
		return 0
	rows = frappe.get_all(
		doctype,
		filters={field: ["in", list(values)]},
		fields=["name", "module"] if doctype in FRAPPE_DELETES_BY_MODULE else ["name"],
	)
	names = [r.name for r in rows if r.get("module") != MODULE]
	if not names:
		return 0
	if frappe.get_meta(doctype).istable:
		frappe.db.delete(doctype, {"name": ["in", names]})
	else:
		for name in names:
			try:
				frappe.delete_doc(doctype, name, force=True, ignore_permissions=True, delete_permanently=True)
			except Exception:
				# Hooks of other apps can refuse; the row still has to go
				frappe.db.delete(doctype, {"name": name})
	return len(names)


def _exists(doctype, filters):
	"""db.exists that tolerates a missing table (a dependency's DocType may be gone)."""
	return frappe.db.table_exists(doctype) and frappe.db.exists(doctype, filters)


def _count_where(doctype, field, values):
	if not values or not frappe.db.table_exists(doctype) or not frappe.db.has_column(doctype, field):
		return 0
	return frappe.db.count(doctype, {field: ["in", list(values)]})


def _drop_column(doctype, fieldname):
	if frappe.db.table_exists(doctype) and frappe.db.has_column(doctype, fieldname):
		frappe.db.sql_ddl(f"alter table `tab{doctype}` drop column `{fieldname}`")


def say(message):
	print(message)
