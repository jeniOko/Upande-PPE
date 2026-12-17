"""Shared helpers: settings, company defaults, replacement reasons, holdings and the audit log.

Every change to a holding's status goes through `set_holding_status`, so the
PPE Audit Log is a complete, ordered history of each issued item.
"""

import functools

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, date_diff, flt, getdate, now_datetime, nowdate

# Holdings the employee still has (or that are with the cleaner / repairer)
ACTIVE_HOLDING_STATUSES = ("In Use", "In Cleaning", "In Repair", "Due for Replacement", "Expired")
# Holdings whose story is over; the inspection schedule stops when a row reaches one
# Consumed: a disposable item, worn once and never collected back
CLOSED_HOLDING_STATUSES = ("Replaced", "Lost", "Returned", "Returned to Stock", "Written Off", "Disposed", "Consumed")

PPE_STOCK_ENTRY_TYPES = {
	"PPE Issue": "Material Issue",
	"PPE Return": "Material Receipt",
	"PPE Disposal Collection": "Material Receipt",
	"PPE Disposal": "Material Issue",
	"PPE Repair Materials": "Material Issue",
}


# ── system actions ───────────────────────────────────────────────────────────


def as_system(fn):
	"""Run `fn` as a system action, for the stock documents PPE raises on someone's behalf.

	An approver, cleaner or repairer needs no rights over Items or Stock Entries just to
	approve a request or record a repair; ERPNext checks Item permission regardless of
	ignore_permissions. The person who triggered it stays on record: `acting_user()` is
	stamped as the owner of what is created, and the audit log keeps their name.
	"""

	@functools.wraps(fn)
	def wrapper(*args, **kwargs):
		user = frappe.session.user
		if user == "Administrator" or frappe.flags.ppe_acting_user:
			return fn(*args, **kwargs)
		# set_user resets the session id, session data and form_dict; keep the request's own
		session, form_dict = dict(frappe.local.session), frappe.local.form_dict
		frappe.flags.ppe_acting_user = user
		frappe.set_user("Administrator")
		try:
			return fn(*args, **kwargs)
		finally:
			frappe.set_user(user)
			frappe.local.session.update(session)
			frappe.local.form_dict = form_dict
			frappe.flags.ppe_acting_user = None

	return wrapper


def acting_user():
	return frappe.flags.ppe_acting_user or frappe.session.user


# ── settings ─────────────────────────────────────────────────────────────────


def get_settings():
	return frappe.get_cached_doc("PPE Settings")


def is_enabled(flag):
	return bool(cint(get_settings().get(flag)))


def get_company_defaults(company, required_fields=None):
	"""Row of PPE Settings > Company Defaults for `company`, as a dict.

	`required_fields` lists fieldnames that must be set; a clear error names
	the missing ones so the user knows exactly what to configure.
	"""
	row = next((d for d in get_settings().company_defaults if d.company == company), None)
	values = frappe._dict(row.as_dict() if row else {})

	missing = [f for f in (required_fields or []) if not values.get(f)]
	if missing:
		labels = [_(frappe.get_meta("PPE Company Default").get_label(f)) for f in missing]
		frappe.throw(
			_("Set {0} for {1} in PPE Settings > Company Defaults.").format(
				", ".join(frappe.bold(l) for l in labels), frappe.bold(company)
			),
			title=_("PPE Settings Incomplete"),
		)
	return values


@frappe.whitelist()
def get_client_settings():
	"""The switches the forms need, without exposing accounts or roles."""
	settings = get_settings()
	reasons = get_replacement_reasons()
	return {
		"enable_ppe_cleaning": cint(settings.enable_ppe_cleaning),
		"enable_ppe_repair": cint(settings.enable_ppe_repair),
		"enable_ppe_charges": cint(settings.enable_ppe_charges),
		"enable_biometric_acknowledgement": cint(settings.enable_biometric_acknowledgement),
		"acknowledgement_timing": settings.acknowledgement_timing,
		"early_replacement_warning": flt(settings.early_replacement_warning),
		"charge_approver_role": settings.charge_approver_role,
		"is_charge_approver": is_charge_approver(),
		"max_deduction_installments": cint(settings.max_deduction_installments) or 1,
		"exit_return_waiting_period": cint(settings.exit_return_waiting_period),
		"warehouse_per_item_row": cint(settings.warehouse_per_item_row),
		"repair_service_item": settings.repair_service_item,
		"early_inspection_days": cint(settings.early_inspection_days),
		"allow_visitor_covers": cint(settings.allow_visitor_covers),
		"visitor_cover_approval": cint(settings.visitor_cover_approval),
		"ppe_approver_mandatory": cint(settings.ppe_approver_mandatory),
		"replacement_reasons": reasons,
	}


@frappe.whitelist()
def get_return_warehouses(company):
	"""Default warehouses for a return dialog: the issue store and the disposal warehouse."""
	frappe.has_permission("PPE Assignment", "read", throw=True)
	row = get_company_defaults(company) if company else {}
	return {"issue_warehouse": row.get("issue_warehouse"), "disposal_warehouse": row.get("disposal_warehouse")}


def boot_session(bootinfo):
	if frappe.session.user == "Guest":
		return
	try:
		bootinfo.ppe = get_client_settings()
	except frappe.DoesNotExistError:
		pass


# ── PPE items ────────────────────────────────────────────────────────────────


def get_ppe_item_groups():
	"""Configured PPE item groups plus every group nested under them."""

	def compute():
		roots = [d.item_group for d in get_settings().ppe_item_groups]
		groups = set()
		for root in roots:
			lft, rgt = frappe.db.get_value("Item Group", root, ["lft", "rgt"]) or (None, None)
			if lft is None:
				continue
			groups.update(
				frappe.get_all("Item Group", filters={"lft": [">=", lft], "rgt": ["<=", rgt]}, pluck="name")
			)
		return sorted(groups)

	return frappe.cache.get_value("upande_ppe:ppe_item_groups", generator=compute)


def clear_ppe_cache(*args, **kwargs):
	frappe.cache.delete_value("upande_ppe:ppe_item_groups")


def is_ppe_item(item_code):
	groups = get_ppe_item_groups()
	if not groups:
		return False
	return frappe.get_cached_value("Item", item_code, "item_group") in groups


def validate_ppe_items(rows, fieldname="item_code"):
	groups = get_ppe_item_groups()
	if not groups:
		frappe.throw(
			_("No PPE Item Groups are set. Add them in PPE Settings > General first."),
			title=_("PPE Settings Incomplete"),
		)
	bad = [
		_("Row {0}: {1}").format(d.idx, frappe.bold(d.get(fieldname)))
		for d in rows
		if d.get(fieldname) and frappe.get_cached_value("Item", d.get(fieldname), "item_group") not in groups
	]
	if bad:
		frappe.throw(
			_("These items are not in a PPE item group:") + "<br>" + "<br>".join(bad),
			title=_("Not a PPE Item"),
		)


@frappe.whitelist()
def ppe_item_query(doctype, txt, searchfield, start, page_len, filters):
	"""Link query limited to PPE items; `filters.template` narrows to its size variants.

	`filters.pick`: a new line. A sized item is listed once (its size is picked after); its sizes
	are listed too once something is typed, for people who know the size's own code."""
	filters = frappe.parse_json(filters) if isinstance(filters, str) else (filters or {})
	groups = get_ppe_item_groups() or [""]
	conditions = {"item_group": ["in", groups], "disabled": 0}
	if filters.get("template"):
		conditions["variant_of"] = filters["template"]
	elif filters.get("pick"):
		if not (txt or "").strip():
			conditions["variant_of"] = ["is", "not set"]
	elif not filters.get("include_templates"):
		conditions["has_variants"] = 0

	or_filters = {"name": ["like", f"%{txt}%"], "item_name": ["like", f"%{txt}%"]}
	return frappe.get_all(
		"Item",
		filters=conditions,
		or_filters=or_filters,
		fields=["name", "item_name", "item_group"],
		start=start,
		page_length=page_len,
		order_by="name",
		as_list=True,
	)


@frappe.whitelist()
def ppe_filter_options(kind, txt=""):
	"""Choices for the reports' PPE Item / Item Group filters: PPE only, for anyone who may read
	PPE reports. (A Link filter would also make Frappe check Item read rights, which HR roles
	do not have, and show a warning even though the report runs.)"""
	frappe.has_permission("PPE Assignment", "read", throw=True)
	txt = (txt or "").lower()
	if kind == "item_group":
		return [g for g in get_ppe_item_groups() if txt in g.lower()][:50]
	rows = ppe_item_query("Item", txt, "name", 0, 50, {"include_templates": 1})
	return [{"value": code, "label": code if name == code else f"{code}: {name}"} for code, name, *_ in rows]


# ── replacement reasons ──────────────────────────────────────────────────────


def get_replacement_reasons(include_disabled=False):
	return [
		{
			"reason": d.reason,
			"applicable_to_cost_recovery": cint(d.applicable_to_cost_recovery),
			"requires_old_item_return": cint(d.requires_old_item_return),
			"requires_attachment": cint(d.requires_attachment),
			"disabled": cint(d.disabled),
			"description": d.description,
		}
		for d in get_settings().replacement_reasons
		if include_disabled or not d.disabled
	]


def get_reason(reason):
	return next((r for r in get_replacement_reasons(include_disabled=True) if r["reason"] == reason), None)


# Submittable PPE documents whose attachments are evidence
EVIDENCE_DOCTYPES = (
	"PPE Assignment",
	"PPE Inspection",
	"PPE Cleaning",
	"PPE Repair",
	"PPE Disposal",
	"PPE Exit Clearance",
	"Bulk PPE Assignment",
)


def attach_evidence(doc, file_url, fieldname=None):
	"""Tie an uploaded file to the document, so it shows under Attachments in the sidebar
	(a file uploaded from a pop-up is not attached to anything)."""
	if not file_url:
		return
	name = frappe.db.get_value(
		"File", {"file_url": file_url, "attached_to_doctype": doc.doctype, "attached_to_name": doc.name}, "name"
	) or frappe.db.get_value("File", {"file_url": file_url, "attached_to_name": ["is", "not set"]}, "name")
	values = {"attached_to_doctype": doc.doctype, "attached_to_name": doc.name, "attached_to_field": fieldname}
	if name:
		frappe.db.set_value("File", name, values)
	else:
		frappe.get_doc({"doctype": "File", "file_url": file_url, **values}).insert(ignore_permissions=True)


def protect_evidence(doc, method=None):
	"""File.on_trash: an attachment on a submitted PPE document is part of its record."""
	if frappe.flags.in_uninstall or doc.attached_to_doctype not in EVIDENCE_DOCTYPES or not doc.attached_to_name:
		return
	if frappe.db.get_value(doc.attached_to_doctype, doc.attached_to_name, "docstatus") == 1:
		frappe.throw(
			_("{0} is attached to submitted {1} {2} and is kept as evidence. Cancel the document to remove it.").format(
				doc.file_name or doc.file_url, _(doc.attached_to_doctype), doc.attached_to_name
			),
			title=_("Attachment Protected"),
		)


def clear_for_amendment(doc, keep=(), keep_in_rows=()):
	"""An amendment starts fresh: Frappe copies every field when amending, including the
	results of processing the cancelled original (statuses, stock entries, requests, charges).
	Reset those (the no-copy fields) to their defaults, keeping only what defines the document."""
	if not doc.get("amended_from"):
		return
	always = {"naming_series", "amended_from"}

	def reset(d, skip):
		for df in d.meta.fields:
			if df.no_copy and df.fieldname not in always and df.fieldname not in skip:
				d.set(df.fieldname, df.default if df.default not in (None, "") else None)

	reset(doc, set(keep))
	for table in doc.meta.get_table_fields():
		for row in doc.get(table.fieldname) or []:
			reset(row, set(keep_in_rows))


def dimension_values(doc):
	"""The doc's Accounting Dimension values ({fieldname: value}), to carry onto the documents it creates."""
	if not doc:
		return {}
	from erpnext.accounts.doctype.accounting_dimension.accounting_dimension import get_accounting_dimensions

	return {f: doc.get(f) for f in get_accounting_dimensions() if doc.get(f)}


@frappe.whitelist()
def item_has_sizes(item_code):
	"""Whether an item is a template with size variants (for PPE staff who may not read Items)."""
	frappe.has_permission("PPE Kit", "read", throw=True)
	return cint(frappe.db.get_value("Item", item_code, "has_variants"))


def item_label(item_code, item_name=None):
	"""How an item is named to people: its code, with its name when that says more."""
	if not item_code:
		return ""
	item_name = item_name or frappe.get_cached_value("Item", item_code, "item_name")
	return f"{item_code}: {item_name}" if item_name and item_name != item_code else item_code


def item_template(item_code):
	"""The template an item is a size of, or the item itself."""
	return frappe.get_cached_value("Item", item_code, "variant_of") or item_code


def is_other_size(item_code, other):
	"""True when `other` is a different size (variant) of the same template as `item_code`."""
	if not other or other == item_code or not frappe.get_cached_value("Item", other, "variant_of"):
		return False
	return item_template(other) == item_template(item_code)


def apply_size_change(row_name, new_item, reference, remarks=None):
	"""Swap a not-yet-issued assignment line to another size of the same item, without re-approval."""
	row = frappe.db.get_value("PPE Assignment Item", row_name, ["parent", "item_code", "item_name"], as_dict=True)
	from upande_ppe.ppe_management.sizes import remember_sizes, size_label

	new_name = frappe.get_cached_value("Item", new_item, "item_name")
	frappe.db.set_value(
		"PPE Assignment Item",
		row_name,
		{"item_code": new_item, "item_name": new_name, "size": size_label(new_item)},
		update_modified=False,
	)
	employee = frappe.db.get_value("PPE Assignment", row.parent, "employee")
	remember_sizes(employee, [new_item], reference)
	log_event(
		_("Size changed"),
		"Holding",
		reference=reference,
		holding=get_holding(row_name),
		remarks=" · ".join(filter(None, [f"{row.item_name} → {new_name}", remarks])),
	)
	add_comment(frappe.get_doc("PPE Assignment", row.parent), _("Size changed: {0} → {1}").format(row.item_name, new_name))


def validate_after_joining(employee, date, label, row_label=None):
	"""Nothing PPE happens to an employee before they joined."""
	if not employee or not date:
		return
	joined = frappe.get_cached_value("Employee", employee, "date_of_joining")
	if joined and getdate(date) < getdate(joined):
		frappe.throw(
			_("{0}{1} ({2}) cannot be before {3} joined on {4}.").format(
				f"{row_label}: " if row_label else "",
				_(label),
				frappe.format(date, {"fieldtype": "Date"}),
				frappe.get_cached_value("Employee", employee, "employee_name") or employee,
				frappe.format(joined, {"fieldtype": "Date"}),
			),
			title=_("Before Date of Joining"),
		)


def validate_reason(reason, row_label=None, allow_disabled=False):
	"""Reasons are a closed list; no free text."""
	if not reason:
		return None
	r = get_reason(reason)
	prefix = f"{row_label}: " if row_label else ""
	if not r:
		frappe.throw(
			prefix + _("{0} is not a Replacement Reason. Pick one from the list in PPE Settings.").format(frappe.bold(reason)),
			title=_("Invalid Reason"),
		)
	if r["disabled"] and not allow_disabled:
		frappe.throw(prefix + _("Replacement Reason {0} is disabled.").format(frappe.bold(reason)), title=_("Invalid Reason"))
	return r


# ── holdings ─────────────────────────────────────────────────────────────────

HOLDING_FIELDS = [
	"name",
	"parent",
	"item_code",
	"item_name",
	"item_group",
	"qty",
	"issued_qty",
	"returned_qty",
	"rate",
	"amount",
	"issue_date",
	"expiry_date",
	"holding_status",
	"lifespan_years",
	"next_inspection",
	"warehouse",
	"replacement_reason",
	"applicable_to_cost_recovery",
	"mark_for_disposal",
	"old_item_returned",
]


def get_holding(row_name, for_update=False):
	row = frappe.db.get_value("PPE Assignment Item", row_name, HOLDING_FIELDS, as_dict=True, for_update=for_update)
	if not row:
		frappe.throw(_("Holding row {0} not found").format(row_name))
	parent = frappe.db.get_value(
		"PPE Assignment",
		row.parent,
		["employee", "employee_name", "company", "department", "designation", "branch", "docstatus"],
		as_dict=True,
	)
	row.update(parent)
	row.ppe_assignment = row.parent
	return row


def item_with_sizes(item_code):
	"""An item and, for a sized template, all its sizes."""
	if not item_code:
		return None
	return [item_code, *frappe.get_all("Item", filters={"variant_of": item_code}, pluck="name")]


def drop_blank_rows(doc, table, key):
	"""Frappe starts a table with one empty row; drop it (and any other empty row) before filling."""
	doc.set(table, [d for d in doc.get(table) if d.get(key)])


def get_employee_holdings(employee=None, statuses=ACTIVE_HOLDING_STATUSES, item_groups=None, filters=None, items=None):
	"""Issued rows for one or many employees, newest first. `items`: item codes to keep."""
	ai = frappe.qb.DocType("PPE Assignment Item")
	pa = frappe.qb.DocType("PPE Assignment")
	q = (
		frappe.qb.from_(ai)
		.join(pa)
		.on(ai.parent == pa.name)
		.select(
			ai.name.as_("ppe_assignment_item"),
			pa.name.as_("ppe_assignment"),
			pa.employee,
			pa.employee_name,
			pa.company,
			pa.department,
			pa.designation,
			ai.item_code,
			ai.item_name,
			ai.item_group,
			ai.size,
			(ai.issued_qty - ai.returned_qty).as_("qty"),  # what the employee still has
			ai.rate,
			ai.amount,
			ai.issue_date,
			ai.expiry_date,
			ai.holding_status,
			ai.lifespan_years,
			ai.next_inspection,
		)
		.where(pa.docstatus == 1)
		.where(ai.issued_qty > 0)
		.where(ai.holding_status.isin(list(statuses)))
		.orderby(ai.issue_date, order=frappe.qb.desc)
	)
	if employee:
		q = q.where(pa.employee.isin(employee if isinstance(employee, list | tuple) else [employee]))
	if item_groups:
		q = q.where(ai.item_group.isin(list(item_groups)))
	if items:
		q = q.where(ai.item_code.isin(list(items)))
	if filters:
		# Who someone is today (current department etc.), not the snapshot taken at issue
		emp = frappe.qb.DocType("Employee")
		q = q.join(emp).on(emp.name == pa.employee)
		for key, value in filters.items():
			if value:
				q = q.where((pa.company if key == "company" else emp[key]) == value)
	return q.run(as_dict=True)


@frappe.whitelist()
def get_current_holdings(employee, statuses=None):
	frappe.has_permission("PPE Assignment", "read", throw=True)
	if not employee:
		frappe.throw(_("Choose the employee first."))
	statuses = frappe.parse_json(statuses) if statuses else ACTIVE_HOLDING_STATUSES
	return get_held_ppe(employee, statuses)


def get_held_ppe(employee, statuses=ACTIVE_HOLDING_STATUSES, items=None):
	"""What the employee holds now, of the PPE Item Groups in PPE Settings (all, if none are set)."""
	return get_employee_holdings(employee, statuses, item_groups=get_ppe_item_groups() or None, items=items)


def _list(value):
	if not value:
		return []
	return frappe.parse_json(value) if isinstance(value, str) else list(value)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def held_item_query(doctype, txt, searchfield, start, page_len, filters):
	"""Link query for picking a held item on a line, as on any form: the PPE items the employee
	(`filters.employee`) holds in `filters.statuses`, less holdings already on the form
	(`filters.exclude`). One entry per item, saying how many holdings and where from."""
	frappe.has_permission("PPE Assignment", "read", throw=True)
	if not filters.get("employee"):
		return []
	exclude = set(_list(filters.get("exclude"))) | busy_elsewhere(filters.get("doctype"), filters.get("docname"))
	txt = (txt or "").lower()
	by_item = {}
	for h in get_held_ppe(filters["employee"], _list(filters.get("statuses")) or ACTIVE_HOLDING_STATUSES):
		if h.ppe_assignment_item in exclude:
			continue
		if txt and txt not in h.item_code.lower() and txt not in (h.item_name or "").lower():
			continue
		by_item.setdefault(h.item_code, []).append(h)
	out = []
	for code, rows in sorted(by_item.items()):
		where = rows[0].ppe_assignment if len(rows) == 1 else _("{0} holdings").format(len(rows))
		out.append((code, rows[0].item_name, _("Qty {0} · {1}").format(frappe.format(sum(flt(r.qty) for r in rows)), where)))
	return out[cint(start) : cint(start) + cint(page_len)]


@frappe.whitelist()
def get_held_item_holdings(employee, item_code, statuses=None, exclude=None, doctype=None, docname=None):
	"""The employee's holdings of this item (oldest issue first), for the line it was picked on."""
	frappe.has_permission("PPE Assignment", "read", throw=True)
	exclude = set(_list(exclude)) | busy_elsewhere(doctype, docname)
	return find_held(employee, item_code, _list(statuses) or ACTIVE_HOLDING_STATUSES, exclude)


@frappe.whitelist()
def held_items_summary(employee, statuses=None, doctype=None, docname=None):
	"""Why an employee's Item list may be empty: how many holdings can be picked, and the open
	documents of this kind that already have the rest."""
	frappe.has_permission("PPE Assignment", "read", throw=True)
	held = get_held_ppe(employee, _list(statuses) or ACTIVE_HOLDING_STATUSES)
	busy = busy_elsewhere(doctype, docname)
	taken = [h for h in held if h.ppe_assignment_item in busy]
	on_docs = []
	if taken and doctype in ("PPE Cleaning", "PPE Repair"):
		on_docs = frappe.get_all(
			f"{doctype} Item",
			filters={"ppe_assignment_item": ["in", [h.ppe_assignment_item for h in taken]], "parenttype": doctype},
			fields=["parent", "item_code"],
		)
	return {"held": len(held), "available": len(held) - len(taken), "on_docs": on_docs}


def busy_elsewhere(doctype, docname):
	"""Holdings already on another open document of this kind (one cleaning or repair at a time)."""
	if doctype not in ("PPE Cleaning", "PPE Repair"):
		return set()
	from upande_ppe.ppe_management.doctype.ppe_cleaning.ppe_cleaning import CLOSED_LINES, holdings_on_open_docs

	if doctype == "PPE Repair":
		from upande_ppe.ppe_management.doctype.ppe_repair.ppe_repair import CLOSED_LINES
	return holdings_on_open_docs(doctype, docname, CLOSED_LINES)


def find_held(employee, item_code, statuses, exclude=()):
	rows = [h for h in get_held_ppe(employee, statuses, items=[item_code]) if h.ppe_assignment_item not in set(exclude)]
	return sorted(rows, key=lambda h: (h.issue_date or getdate("1900-01-01"), h.ppe_assignment_item))


def resolve_holding_rows(rows, employee_of, statuses, label=None, busy=()):
	"""Lines where an item was picked but not its holding (typed in, imported): the employee's
	oldest holding of that item not already on the form. Throws when they hold none."""
	taken = {d.ppe_assignment_item for d in rows if d.get("ppe_assignment_item")} | set(busy)
	for d in rows:
		if d.get("ppe_assignment_item") or not d.get("item_code"):
			continue
		employee = employee_of(d)
		held = find_held(employee, d.item_code, statuses, taken)
		if not held:
			frappe.throw(
				_("Row {0}: {1} has no {2} that is {3}.").format(
					d.idx,
					frappe.bold(frappe.db.get_value("Employee", employee, "employee_name") or employee),
					frappe.bold(d.item_code),
					" / ".join(_(s) for s in statuses),
				),
				title=label or _("Not Held"),
			)
		h = held[0]
		d.ppe_assignment_item = h.ppe_assignment_item
		d.ppe_assignment = h.ppe_assignment
		taken.add(h.ppe_assignment_item)


def set_holding_status(
	row_name,
	status,
	reference=None,
	event=None,
	remarks=None,
	values=None,
	log=True,
):
	"""Move a holding to `status`, write the audit entry and keep dependants in step.

	`reference` is the document causing the change (it becomes the closing
	document when the holding closes). Returns the previous status.
	"""
	row = get_holding(row_name, for_update=True)
	previous = row.holding_status
	updates = dict(values or {})
	if previous != status:
		updates.update(holding_status=status, status_changed_on=now_datetime())
		if status in CLOSED_HOLDING_STATUSES and reference:
			updates.update(closing_document_type=reference.doctype, closing_document=reference.name)
		elif status not in CLOSED_HOLDING_STATUSES:
			updates.update(closing_document_type=None, closing_document=None)
	if updates:
		frappe.db.set_value("PPE Assignment Item", row_name, updates, update_modified=False)

	if previous != status:
		if log:
			log_event(
				event or _("Holding {0}").format(status),
				"Holding",
				reference=reference,
				holding=row,
				from_status=previous,
				to_status=status,
				remarks=remarks,
			)
		if status in CLOSED_HOLDING_STATUSES:
			from upande_ppe.ppe_management.inspection_plan import cancel_planned

			cancel_planned(row_name, _("Holding {0}").format(status))
		from upande_ppe.ppe_management.serials import follow

		follow(row_name, previous, status, reference=reference, event=event, remarks=remarks)
		update_assignment_closed_status(row.parent)
	return previous


def get_previous_holding_status(row_name, before_status=None):
	"""Status a holding had before its latest move (from the audit log)."""
	filters = {"ppe_assignment_item": row_name, "category": "Holding"}
	if before_status:
		filters["to_status"] = before_status
	last = frappe.get_all("PPE Audit Log", filters=filters, fields=["from_status"], order_by="name desc", limit=1)
	return (last[0].from_status if last else None) or "In Use"


def update_assignment_closed_status(assignment):
	doc = frappe.db.get_value("PPE Assignment", assignment, ["docstatus", "status"], as_dict=True)
	if not doc or doc.docstatus != 1 or doc.status not in ("Issued", "Closed"):
		return
	rows = frappe.get_all(
		"PPE Assignment Item",
		filters={"parent": assignment, "parenttype": "PPE Assignment", "issued_qty": [">", 0]},
		pluck="holding_status",
	)
	closed = bool(rows) and all(s in CLOSED_HOLDING_STATUSES for s in rows)
	new_status = "Closed" if closed else "Issued"
	if new_status != doc.status:
		frappe.db.set_value("PPE Assignment", assignment, "status", new_status, update_modified=False)


def remaining_life_fraction(issue_date, expiry_date, on_date=None):
	"""Share of the item's life still left (1 = new, 0 = expired). No expiry = 1."""
	if not issue_date or not expiry_date:
		return 1.0
	life = date_diff(expiry_date, issue_date)
	if life <= 0:
		return 0.0
	used = date_diff(on_date or nowdate(), issue_date)
	return max(0.0, min(1.0, 1 - used / life))


def remaining_value(amount, issue_date, expiry_date, on_date=None):
	return flt(flt(amount) * remaining_life_fraction(issue_date, expiry_date, on_date), 2)


def expiry_from(issue_date, lifespan_years):
	"""Expiry for a lifespan in years: whole years are calendar years (15 Jul -> 15 Jul),
	fractions count 365 days a year (0.25 -> 91 days). 0 or blank means no expiry."""
	years = flt(lifespan_years)
	if years <= 0:
		return None
	if years == int(years):
		return add_months(getdate(issue_date), int(years) * 12)
	return add_days(getdate(issue_date), max(1, round(years * 365)))


# ── roles ────────────────────────────────────────────────────────────────────


def is_charge_approver(user=None):
	role = get_settings().charge_approver_role or "HR Manager"
	roles = frappe.get_roles(user)
	return role in roles or "System Manager" in roles


def check_charge_approver():
	if not is_charge_approver():
		frappe.throw(
			_("Only users with the {0} role can decide PPE charges.").format(
				frappe.bold(get_settings().charge_approver_role or "HR Manager")
			),
			frappe.PermissionError,
		)


# ── audit log ────────────────────────────────────────────────────────────────


def log_event(
	event,
	category,
	reference=None,
	holding=None,
	employee=None,
	from_status=None,
	to_status=None,
	remarks=None,
	qty=None,
	amount=None,
	company=None,
	item_code=None,
):
	"""Append one immutable row to the PPE Audit Log.

	`reference` is the document that caused the event; `holding` is the
	assignment row it concerns (a dict from `get_holding`), when there is one.
	"""
	holding = holding or frappe._dict()
	log = frappe.get_doc(
		{
			"doctype": "PPE Audit Log",
			"timestamp": now_datetime(),
			# The person who acted, even when the work ran with system rights
			"user": acting_user(),
			"event": event,
			"category": category,
			"company": company or holding.get("company") or (reference and reference.get("company")),
			"employee": employee or holding.get("employee") or (reference and reference.get("employee")),
			"employee_name": holding.get("employee_name") or (reference and reference.get("employee_name")),
			"item_code": item_code or holding.get("item_code"),
			"qty": qty if qty is not None else holding.get("issued_qty"),
			"amount": amount,
			"ppe_assignment": holding.get("parent")
			or (reference.name if reference and reference.doctype == "PPE Assignment" else None),
			"ppe_assignment_item": holding.get("name"),
			"from_status": from_status,
			"to_status": to_status,
			"reference_doctype": reference.doctype if reference else None,
			"reference_name": reference.name if reference else None,
			"remarks": remarks,
		}
	)
	if log.employee and not log.employee_name:
		log.employee_name = frappe.get_cached_value("Employee", log.employee, "employee_name")
	log.flags.ignore_permissions = True
	log.flags.ignore_links = True
	log.insert()
	return log.name


@frappe.whitelist()
def get_activity(doctype, name):
	"""Audit entries for a document's activity tab: its own events plus its holdings'."""
	frappe.has_permission(doctype, "read", doc=name, throw=True)
	conditions = [{"reference_doctype": doctype, "reference_name": name}]
	if doctype == "PPE Assignment":
		conditions.append({"ppe_assignment": name})
	elif doctype == "Employee":
		conditions = [{"employee": name}]

	rows = []
	seen = set()
	for c in conditions:
		for r in frappe.get_all(
			"PPE Audit Log",
			filters=c,
			fields=[
				"name",
				"timestamp",
				"user",
				"event",
				"category",
				"item_code",
				"qty",
				"amount",
				"from_status",
				"to_status",
				"reference_doctype",
				"reference_name",
				"remarks",
				"ppe_assignment",
			],
			order_by="name desc",
			limit=300,
		):
			if r.name not in seen:
				seen.add(r.name)
				rows.append(r)
	rows.sort(key=lambda r: r.name, reverse=True)
	names = {}
	for r in rows:
		if r.user not in names:
			names[r.user] = frappe.utils.get_fullname(r.user)
		r.user_fullname = names[r.user]
		r.item_name = frappe.get_cached_value("Item", r.item_code, "item_name") if r.item_code else None
		# Moves made by the daily job carry no document
		r.automatic = not r.reference_name and r.user == "Administrator"
	return rows


def add_comment(doc, text):
	"""Info comment on the document timeline, alongside the audit log."""
	doc.add_comment("Info", text)


def get_cost_center(company, employee=None):
	"""Where an employee's PPE cost goes: their Payroll Cost Center, else their Department's
	Payroll Cost Center (both HRMS fields), else the PPE Settings default for the company,
	else the company's. A cost center of another company is skipped."""
	if employee:
		emp = frappe.get_cached_value("Employee", employee, ["payroll_cost_center", "department"], as_dict=True) or {}
		candidates = [emp.get("payroll_cost_center")]
		if emp.get("department"):
			candidates.append(frappe.get_cached_value("Department", emp["department"], "payroll_cost_center"))
		for cc in candidates:
			if cc and frappe.get_cached_value("Cost Center", cc, "company") == company:
				return cc
	return get_default_cost_center(company)


def get_default_cost_center(company):
	return get_company_defaults(company).get("default_cost_center") or frappe.get_cached_value(
		"Company", company, "cost_center"
	)


# ── deleting PPE documents ───────────────────────────────────────────────────

PPE_PARENT_DOCTYPES = (
	"PPE Assignment",
	"Bulk PPE Assignment",
	"PPE Inspection",
	"PPE Cleaning",
	"PPE Repair",
	"PPE Disposal",
	"PPE Exit Clearance",
)


def release_links_on_delete(doc, method=None):
	"""Before a PPE document is deleted, drop the references other documents keep to it, so two
	cancelled PPE documents that point at each other can both be deleted. References from PPE
	documents (history) and from cancelled or draft documents are cleared; a submitted ERPNext
	document that still points here keeps the delete from going through. Runs before Frappe's
	own link check (on_trash). Amendment links are left as Frappe keeps them."""
	from frappe.model.dynamic_links import get_dynamic_link_map
	from frappe.model.rename_doc import get_link_fields

	def owner_of(dt, row):
		return (row.get("parenttype") or dt), (row.get("parent") or row.name)

	def clear(dt, row, fields):
		parent_dt, parent_name = owner_of(dt, row)
		if parent_dt == doc.doctype and parent_name == doc.name:
			return  # this document's own rows
		if parent_dt == "PPE Audit Log":
			return  # the audit trail keeps its references (and never blocks a delete)
		if parent_dt in PPE_PARENT_DOCTYPES or row.docstatus != 1:
			frappe.db.set_value(dt, row.name, {f: None for f in fields}, update_modified=False)

	for lf in get_link_fields(doc.doctype):
		dt, field = lf["parent"], lf["fieldname"]
		if lf.get("issingle") or field == "amended_from":
			continue
		meta = frappe.get_meta(dt)
		fields = ["name", "docstatus"] + (["parent", "parenttype"] if meta.istable else [])
		for row in frappe.get_all(dt, filters={field: doc.name}, fields=fields):
			clear(dt, row, [field])

	for df in get_dynamic_link_map().get(doc.doctype, []):
		meta = frappe.get_meta(df.parent)
		if meta.issingle:
			continue
		fields = ["name", "docstatus"] + (["parent", "parenttype"] if meta.istable else [])
		for row in frappe.get_all(df.parent, filters={df.options: doc.doctype, df.fieldname: doc.name}, fields=fields):
			clear(df.parent, row, [df.fieldname, df.options])
