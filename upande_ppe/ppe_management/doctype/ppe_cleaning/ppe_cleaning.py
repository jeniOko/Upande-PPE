# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""PPE Cleaning: a dry-cleaning ticket that follows kits out and back.

No stock moves; the items stay the employee's holdings throughout. Defects are
recorded at both handovers so the Cleaning Register (Defects view) shows who is answerable.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, cint, flt, get_link_to_form, getdate, now_datetime, nowdate

from upande_ppe.ppe_management.utils import drop_blank_rows, item_with_sizes
from upande_ppe.ppe_management.utils import (
	clear_for_amendment,
	validate_after_joining,
	add_comment,
	get_employee_holdings,
	get_holding,
	get_previous_holding_status,
	get_reason,
	get_replacement_reasons,
	is_enabled,
	log_event,
	set_holding_status,
)

CLOSED_LINES = ("Returned", "Withdrawn – Unfit", "Sent for Repair")
OPEN_DOC_STATUSES = ("Collected", "Cleaning in Progress", "Ready for Return", "Partly Returned to Employees")
DEFAULT_TURNAROUND_DAYS = 2


class PPECleaning(Document):
	def insert(self, *args, **kwargs):
		# Before Frappe validates links, so an amendment never carries the cancelled original's requests
		clear_for_amendment(self)
		return super().insert(*args, **kwargs)

	def validate(self):
		if not is_enabled("enable_ppe_cleaning"):
			frappe.throw(_("PPE Cleaning is switched off in PPE Settings > Cleaning & Repair."), title=_("Cleaning Disabled"))
		validate_service(self, "cleaned_by", "cleaner")
		for d in self.items:
			validate_after_joining(d.employee, self.collection_date, "Collection Date", _("Row {0}").format(d.idx))
		if not self.expected_return_date:
			turnaround = DEFAULT_TURNAROUND_DAYS
			if self.ppe_cleaning_roster:
				turnaround = cint(frappe.db.get_value("PPE Cleaning Roster", self.ppe_cleaning_roster, "turnaround_days"))
			self.expected_return_date = add_days(self.collection_date, turnaround)
		if getdate(self.expected_return_date) < getdate(self.collection_date):
			frappe.throw(_("Expected Return Date cannot be before the Collection Date."))
		validate_holding_rows(self, ("In Use",), "PPE Cleaning")
		validate_not_on_other_doc(self, CLOSED_LINES)
		self.set_costs()
		self.total_items = len(self.items)
		self.set_status()

	def on_submit(self):
		for d in self.items:
			d.db_set("line_status", "Collected", update_modified=False)
			set_holding_status(
				d.ppe_assignment_item,
				"In Cleaning",
				reference=self,
				event=_("Collected for cleaning"),
				remarks=_("Bag / Tag {0}").format(d.bag_tag_no) if d.bag_tag_no else None,
			)
		self.set_status(update=True)

	def before_cancel(self):
		# A repair raised from a cleaning row, the service request and the log only point here
		from upande_ppe.ppe_management.stock import CANCEL_IGNORED

		self.ignore_linked_doctypes = (*CANCEL_IGNORED, "PPE Repair", "PPE Assignment", "Purchase Invoice")

	def on_cancel(self):
		# Items still out for cleaning go back to what they were; items already returned or sent
		# on to a repair stay as they are
		for d in self.items:
			if frappe.db.get_value("PPE Assignment Item", d.ppe_assignment_item, "holding_status") != "In Cleaning":
				continue
			set_holding_status(
				d.ppe_assignment_item,
				get_previous_holding_status(d.ppe_assignment_item, "In Cleaning"),
				reference=self,
				event=_("Cleaning cancelled"),
			)
		self.set_status(update=True)

	def set_costs(self):
		external = self.cleaned_by == "External Service"
		for d in self.items:
			d.line_cost = flt(self.rate_per_item) * flt(d.qty or 1) if external else 0
		self.total_cleaning_cost = sum(flt(d.line_cost) for d in self.items)

	def set_status(self, update=False):
		status = compute_status(self, cleaning_status)
		if update:
			self.db_set("status", status, update_modified=False)
		else:
			self.status = status

	@frappe.whitelist()
	def get_employees(self):
		self.check_permission("write")
		from upande_ppe.ppe_management.utils import get_ppe_item_groups

		# Within the PPE Item Groups of PPE Settings, narrowed to the group picked here
		groups = item_group_with_descendants(self.item_group) if self.item_group else (get_ppe_item_groups() or None)
		holdings = get_employee_holdings(
			statuses=("In Use",),
			item_groups=groups,
			items=item_with_sizes(self.item_code),
			filters={"company": self.company, "department": self.department, "designation": self.designation},
		)
		added = add_holdings(self, holdings, exclude=holdings_on_open_docs("PPE Cleaning", self.name, CLOSED_LINES))
		if not added:
			frappe.msgprint(_("No more In Use holdings match these filters."), indicator="blue")
		return added


# ── shared by cleaning and repair ────────────────────────────────────────────


def validate_service(doc, by_field, person_field, provider_required=True):
	if doc.get(by_field) == "Internal":
		doc.service_provider = None
	else:
		doc.set(person_field, None)
		if provider_required and not doc.service_provider:
			frappe.throw(_("Set the Service Provider for an external service."))


def validate_holding_rows(doc, allowed_statuses, label):
	from upande_ppe.ppe_management.utils import resolve_holding_rows

	drop_blank_rows(doc, "items", "item_code")
	if doc.docstatus == 0:
		# Lines filled in by hand (employee, then item): their holding, as the form would find it
		from upande_ppe.ppe_management.utils import busy_elsewhere

		resolve_holding_rows(doc.items, lambda d: d.employee, allowed_statuses, busy=busy_elsewhere(doc.doctype, doc.name))
	seen = set()
	for d in doc.items:
		if not d.ppe_assignment_item:
			frappe.throw(_("Row {0}: pick the employee and the item.").format(d.idx))
		if d.ppe_assignment_item in seen:
			frappe.throw(_("Row {0}: the same holding is listed twice.").format(d.idx))
		seen.add(d.ppe_assignment_item)
		h = get_holding(d.ppe_assignment_item)
		if h.employee != d.employee:
			frappe.throw(_("Row {0}: this holding belongs to {1}.").format(d.idx, h.employee_name))
		if h.company != doc.company:
			frappe.throw(_("Row {0}: this holding belongs to another company.").format(d.idx))
		d.ppe_assignment = h.parent
		d.item_code = h.item_code
		d.qty = d.qty or h.issued_qty
		if doc.docstatus == 0 or doc._action == "submit":
			if h.holding_status not in allowed_statuses:
				frappe.throw(
					_("Row {0}: {1} for {2} is {3}, so it cannot go on a {4}.").format(
						d.idx, h.item_name, h.employee_name, frappe.bold(_(h.holding_status)), _(label)
					)
				)


def add_holdings(doc, holdings, exclude=None):
	drop_blank_rows(doc, "items", "ppe_assignment_item")
	existing = {d.ppe_assignment_item for d in doc.items} | set(exclude or ())
	active = {}
	added = 0
	for h in holdings:
		if h.ppe_assignment_item in existing:
			continue
		if h.employee not in active:
			active[h.employee] = frappe.db.get_value("Employee", h.employee, "status") == "Active"
		if not active[h.employee]:
			continue
		doc.append(
			"items",
			{
				"employee": h.employee,
				"employee_name": h.employee_name,
				"ppe_assignment": h.ppe_assignment,
				"ppe_assignment_item": h.ppe_assignment_item,
				"item_code": h.item_code,
				"item_name": h.item_name,
				"qty": h.qty,
			},
		)
		existing.add(h.ppe_assignment_item)
		added += 1
	return added


def holdings_on_open_docs(parent_doctype, exclude_parent, closed_lines):
	"""Holdings already on another draft or open document of this kind."""
	rows = frappe.db.sql(
		f"""select c.ppe_assignment_item from `tab{parent_doctype} Item` c
		join `tab{parent_doctype}` p on p.name = c.parent
		where p.docstatus < 2 and p.name != %s and ifnull(c.line_status, '') not in %s""",
		(exclude_parent or "", closed_lines),
	)
	return {r[0] for r in rows}


def validate_not_on_other_doc(doc, closed_lines):
	if doc.docstatus != 0:
		return
	elsewhere = holdings_on_open_docs(doc.doctype, doc.name, closed_lines)
	clash = [str(d.idx) for d in doc.items if d.ppe_assignment_item in elsewhere]
	if clash:
		frappe.throw(
			_("Rows {0} are already on another open {1}.").format(", ".join(clash), _(doc.doctype)),
			title=_("Already Listed"),
		)


def item_group_with_descendants(item_group):
	lft, rgt = frappe.db.get_value("Item Group", item_group, ["lft", "rgt"])
	return frappe.get_all("Item Group", filters={"lft": [">=", lft], "rgt": ["<=", rgt]}, pluck="name")


def cleaning_status(lines):
	if lines and all(s in CLOSED_LINES for s in lines):
		return "Returned to Employees"
	if "Returned" in lines:
		return "Partly Returned to Employees"
	if lines and all(s in (*CLOSED_LINES, "Cleaned") for s in lines):
		return "Ready for Return"
	if any(s != "Collected" for s in lines):
		return "Cleaning in Progress"
	return "Collected"


def compute_status(doc, line_status_fn):
	"""Status for out-and-back documents; Overdue sticks until everything is back."""
	if doc.docstatus == 0:
		return "Draft"
	if doc.docstatus == 2:
		return "Cancelled"
	status = line_status_fn([d.line_status for d in doc.items])
	if (
		doc.get("status") == "Overdue"
		and status != "Returned to Employees"
		and doc.expected_return_date
		and getdate(doc.expected_return_date) < getdate(nowdate())
	):
		return "Overdue"
	return status


def get_doc_for_action(doctype, name):
	"""A submitted document the user may act on: write permission on it (Role Permission Manager)."""
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("write")
	if doc.docstatus != 1:
		frappe.throw(_("Submit {0} first.").format(_(doctype)))
	return doc


def save_action(doc, event, summary=None):
	doc.set_status()
	doc.flags.ignore_permissions = True
	doc.save()
	if summary:
		add_comment(doc, f"{event}: {summary}")
	return doc


def parse_rows(doc, rows):
	rows = [frappe._dict(r) for r in (frappe.parse_json(rows) if isinstance(rows, str) else rows or [])]
	by_name = {d.name: d for d in doc.items}
	for r in rows:
		if r.get("name") not in by_name:
			frappe.throw(_("Row {0} is not on {1}.").format(r.get("name"), doc.name))
	return rows, by_name


def biometric_receipt(employee):
	"""Latest biometric punch for `employee` within the last 5 minutes, or None if biometrics are off."""
	if not is_enabled("enable_biometric_acknowledgement") or not frappe.db.exists("DocType", "Biometric Logs"):
		return None
	meta = frappe.get_meta("Biometric Logs")
	time_field = next((f for f in ("time", "timestamp") if meta.has_field(f)), "creation")
	since = frappe.utils.add_to_date(now_datetime(), minutes=-5)
	log = frappe.get_all(
		"Biometric Logs",
		filters={"employee": employee, time_field: [">=", since]},
		order_by=f"{time_field} desc",
		limit=1,
		pluck="name",
	)
	if not log:
		frappe.throw(
			_("Ask {0} to punch on the biometric device to confirm receipt, then try again.").format(
				frappe.get_cached_value("Employee", employee, "employee_name")
			),
			title=_("Biometric Confirmation Needed"),
		)
	return log[0]


def validate_return_condition(return_condition, return_remarks):
	if return_condition not in ("No Defect", "Defect Noted"):
		frappe.throw(_("Record the Return Condition: No Defect or Defect Noted."))
	if return_condition == "Defect Noted" and not (return_remarks or "").strip():
		frappe.throw(_("Describe the defect before the item goes back to the employee."))


def parse_return_rows(doc, rows, waiting_status, employee=None):
	"""Items going back to one employee, each with its own condition: [(row, condition, remarks)]."""
	by_name = {d.name: d for d in doc.items}
	out = []
	for r in frappe.parse_json(rows) if isinstance(rows, str) else rows or []:
		d = by_name.get(r.get("name"))
		if not d:
			frappe.throw(_("Row {0} is not on {1}.").format(r.get("name"), doc.name))
		if d.line_status != waiting_status:
			frappe.throw(_("Row {0} ({1}) is not waiting to go back.").format(d.idx, d.item_name or d.item_code))
		condition, remarks = r.get("return_condition"), (r.get("return_remarks") or "").strip()
		try:
			validate_return_condition(condition, remarks)
		except frappe.ValidationError:
			frappe.throw(_("Row {0} ({1}): set No Defect, or Defect Noted with a description.").format(d.idx, d.item_name or d.item_code))
		out.append((d, condition, remarks or None))
	if not out:
		frappe.throw(_("Set the condition of at least one item."))
	employees = {d.employee for d, _c, _r in out}
	if len(employees) > 1 or (employee and employees != {employee}):
		frappe.throw(_("Return items to one employee at a time."))
	return out


def defect_responsibility(received, returned):
	return {
		("Defect Noted", "Defect Noted"): "Pre-existing",
		("No Defect", "Defect Noted"): "Arose During Cleaning",
		("Defect Noted", "No Defect"): "Cleared During Cleaning",
		("No Defect", "No Defect"): "No Defect",
	}.get((received, returned), "")


def default_replacement_reason(preferred):
	reason = get_reason(preferred)
	if reason and not reason["disabled"]:
		return preferred
	enabled = get_replacement_reasons()
	return enabled[0]["reason"] if enabled else None


def make_replacement_draft(holding_name, reason, source, remarks=None):
	"""Draft Replacement assignment for a holding withdrawn from use; the old item goes to disposal."""
	h = get_holding(holding_name)
	row = frappe.db.get_value("PPE Assignment Item", holding_name, ["template_item", "lifespan_years"], as_dict=True)
	reason_row = get_reason(reason) or {}
	doc = frappe.new_doc("PPE Assignment")
	doc.employee = h.employee
	doc.company = h.company
	doc.assignment_type = "Replacement"
	doc.posting_date = nowdate()
	doc.source_doctype = source.doctype
	doc.source_name = source.name
	doc.remarks = remarks
	doc.append(
		"items",
		{
			"item_code": h.item_code,
			"template_item": row.template_item,
			"qty": h.issued_qty,
			"lifespan_years": row.lifespan_years,
			"replacement_reason": reason,
			"applicable_to_cost_recovery": reason_row.get("applicable_to_cost_recovery", 0),
			"replaces": holding_name,
			"mark_for_disposal": 1,
		},
	)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.insert()
	return doc.name


def make_adhoc_inspection(row, source, remarks=None):
	insp = frappe.new_doc("PPE Inspection")
	insp.inspection_type = "Scheduled Check"  # one item, against its checkpoints
	insp.employee = row.employee
	insp.ppe_assignment = row.ppe_assignment
	insp.ppe_assignment_item = row.ppe_assignment_item
	insp.item_code = row.item_code
	insp.inspection_date = nowdate()
	insp.source_doctype = source.doctype
	insp.source_name = source.name
	insp.remarks = remarks
	insp.flags.ignore_permissions = True
	insp.flags.ignore_mandatory = True
	insp.insert()
	return insp.name


def mark_overdue_for(doctype, open_statuses):
	from upande_ppe.ppe_management.tasks import notify

	for name in frappe.get_all(
		doctype,
		filters={"docstatus": 1, "status": ["in", list(open_statuses)], "expected_return_date": ["<", nowdate()]},
		pluck="name",
	):
		doc = frappe.get_doc(doctype, name)
		doc.db_set("status", "Overdue", update_modified=False)
		log_event(_("Overdue"), "Holding", reference=doc, remarks=_("Expected back on {0}").format(doc.expected_return_date))
		notify(
			{doc.owner} - {"Administrator", "Guest"},
			_("{0} {1} is overdue").format(_(doctype), name),
			_("Items were expected back on {0}.").format(frappe.format(doc.expected_return_date, "Date")),
			doctype,
			name,
		)


# ── actions ──────────────────────────────────────────────────────────────────


@frappe.whitelist()
def receive_for_cleaning(name, rows):
	doc = get_doc_for_action("PPE Cleaning", name)
	rows, by_name = parse_rows(doc, rows)
	given = {r.name: r for r in rows}
	pending = [d for d in doc.items if d.line_status == "Collected"]
	if not pending:
		frappe.throw(_("Nothing is waiting to be received."))
	missing = [str(d.idx) for d in pending if not (given.get(d.name) or {}).get("received_condition")]
	if missing:
		frappe.throw(_("Set the Received Condition on every collected row (missing: rows {0}).").format(", ".join(missing)))

	defects = 0
	now = now_datetime()
	for d in pending:
		r = given[d.name]
		if r.received_condition not in ("No Defect", "Defect Noted"):
			frappe.throw(_("Row {0}: Received Condition must be No Defect or Defect Noted.").format(d.idx))
		if r.received_condition == "Defect Noted" and not (r.get("received_remarks") or r.get("received_photo")):
			frappe.throw(_("Row {0}: describe or photograph the defect.").format(d.idx))
		d.received_condition = r.received_condition
		d.received_remarks = r.get("received_remarks")
		d.received_photo = r.get("received_photo")
		d.received_on = now
		d.line_status = "Cleaning in Progress"
		if r.received_condition == "Defect Noted":
			defects += 1
			log_event(
				_("Defect noted at receipt for cleaning"),
				"Holding",
				reference=doc,
				holding=get_holding(d.ppe_assignment_item),
				remarks=d.received_remarks,
			)
	log_event(_("Received for cleaning"), "Holding", reference=doc, qty=len(pending), remarks=_("{0} with defects").format(defects))
	save_action(doc, _("Received for cleaning"), _("{0} rows, {1} with defects").format(len(pending), defects))
	return doc.as_dict()


@frappe.whitelist()
def mark_cleaned(name, rows):
	doc = get_doc_for_action("PPE Cleaning", name)
	rows, by_name = parse_rows(doc, rows)
	reason = default_replacement_reason("Contaminated")
	cleaned = withdrawn = 0
	for r in rows:
		d = by_name[r.name]
		if d.line_status != "Cleaning in Progress":
			frappe.throw(_("Row {0} is {1}; only rows being cleaned can be marked.").format(d.idx, _(d.line_status)))
		if r.outcome == "Cleaned":
			d.line_status = "Cleaned"
			d.cleaned_on = now_datetime()
			cleaned += 1
		elif r.outcome == "Withdrawn – Unfit":
			if not (r.get("remarks") or "").strip():
				frappe.throw(_("Row {0}: say why the item is unfit.").format(d.idx))
			d.line_status = "Withdrawn – Unfit"
			d.return_remarks = r.remarks
			note = _("Withdrawn as unfit during cleaning ({0}): {1}").format(doc.name, r.remarks)
			d.replacement_assignment = make_replacement_draft(d.ppe_assignment_item, reason, doc, note)
			d.ppe_inspection = make_adhoc_inspection(d, doc, note)
			set_holding_status(
				d.ppe_assignment_item, "Due for Replacement", reference=doc, event=_("Withdrawn – unfit after cleaning"), remarks=r.remarks
			)
			withdrawn += 1
		else:
			frappe.throw(_("Row {0}: choose Cleaned or Withdrawn – Unfit.").format(d.idx))
	save_action(doc, _("Cleaning outcome recorded"), _("{0} cleaned, {1} withdrawn").format(cleaned, withdrawn))
	return doc.as_dict()


@frappe.whitelist()
def return_to_employee(name, rows, employee=None):
	doc = get_doc_for_action("PPE Cleaning", name)
	lines = parse_return_rows(doc, rows, "Cleaned", employee)
	employee = lines[0][0].employee
	receipt = biometric_receipt(employee)
	now = now_datetime()
	for d, condition, remarks in lines:
		d.return_condition = condition
		d.return_remarks = remarks
		d.returned_on = now
		d.return_acknowledgement = receipt
		d.line_status = "Returned"
		d.defect_responsibility = defect_responsibility(d.received_condition, condition)
		set_holding_status(
			d.ppe_assignment_item,
			"In Use",
			reference=doc,
			event=_("Returned from cleaning"),
			remarks=" ".join(filter(None, [_(condition), remarks, _("Biometric {0}").format(receipt) if receipt else None])),
		)
	save_action(
		doc,
		_("Returned to employee"),
		_("{0}: {1}").format(
			lines[0][0].employee_name,
			", ".join(f"{d.item_name or d.item_code} ({_(c)})" for d, c, _r in lines),
		),
	)
	return doc.as_dict()


@frappe.whitelist()
def send_for_repair(name, rows):
	doc = get_doc_for_action("PPE Cleaning", name)
	if not is_enabled("enable_ppe_repair"):
		frappe.throw(_("PPE Repair is switched off in PPE Settings."))
	names = frappe.parse_json(rows) if isinstance(rows, str) else rows
	by_name = {d.name: d for d in doc.items}
	picked = []
	for n in names or []:
		d = by_name.get(n)
		if not d:
			frappe.throw(_("Row {0} is not on {1}.").format(n, doc.name))
		if "Defect Noted" not in (d.received_condition, d.return_condition):
			frappe.throw(_("Row {0}: only items with a noted defect can be sent for repair.").format(d.idx))
		if d.ppe_repair or d.line_status in ("Withdrawn – Unfit", "Sent for Repair"):
			frappe.throw(_("Row {0} has already been dealt with.").format(d.idx))
		picked.append(d)
	if not picked:
		frappe.throw(_("Pick at least one row."))

	# One PPE Repair per employee, so each repair's cost belongs to one person
	by_employee = {}
	for d in picked:
		by_employee.setdefault(d.employee, []).append(d)
	repairs = []
	for employee, lines in by_employee.items():
		repair = frappe.new_doc("PPE Repair")
		repair.employee = employee
		repair.company = doc.company
		repair.repair_date = nowdate()
		for d in lines:
			repair.append(
				"items",
				{
					"ppe_assignment": d.ppe_assignment,
					"ppe_assignment_item": d.ppe_assignment_item,
					"item_code": d.item_code,
					"qty": d.qty,
					"reason": default_replacement_reason("Wear and Tear"),
					"fault_description": (d.return_remarks if d.return_condition == "Defect Noted" else d.received_remarks)
					or _("Defect noted during cleaning"),
					"photo_before": d.received_photo,
					"source": "Cleaning",
					"source_reference_type": "PPE Cleaning",
					"source_reference": doc.name,
				},
			)
		repair.flags.ignore_permissions = True
		repair.flags.ignore_mandatory = True
		repair.insert()
		repairs.append(repair.name)
		for d in lines:
			d.ppe_repair = repair.name
			if d.line_status != "Returned":
				d.line_status = "Sent for Repair"
	log_event(_("Sent for repair from cleaning"), "Holding", reference=doc, qty=len(picked), remarks=", ".join(repairs))
	save_action(doc, _("Sent for repair"), ", ".join(get_link_to_form("PPE Repair", r) for r in repairs))
	return repairs


@frappe.whitelist()
def create_inspection(name, row):
	doc = get_doc_for_action("PPE Cleaning", name)
	d = next((d for d in doc.items if d.name == row), None)
	if not d:
		frappe.throw(_("Row {0} is not on {1}.").format(row, name))
	if d.ppe_inspection and frappe.db.get_value("PPE Inspection", d.ppe_inspection, "docstatus") == 0:
		return d.ppe_inspection
	remarks = " / ".join(filter(None, [d.received_remarks, d.return_remarks])) or None
	d.ppe_inspection = make_adhoc_inspection(d, doc, _("Defect noted during cleaning: {0}").format(remarks or "-"))
	save_action(doc, _("Inspection opened"))
	return d.ppe_inspection


def mark_overdue():
	mark_overdue_for("PPE Cleaning", OPEN_DOC_STATUSES)
