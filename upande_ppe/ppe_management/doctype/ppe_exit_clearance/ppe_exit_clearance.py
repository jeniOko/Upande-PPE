# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, cint, flt, get_link_to_form, getdate, now_datetime, nowdate

from upande_ppe.ppe_management.charges import (
	cancel_unrecovered,
	open_charge,
	refresh_charge,
)
from upande_ppe.ppe_management.utils import (
	clear_for_amendment,
	validate_after_joining,
	ACTIVE_HOLDING_STATUSES,
	add_comment,
	check_charge_approver,
	get_holding,
	get_previous_holding_status,
	get_settings,
	log_event,
	set_holding_status,
)

OUTCOMES = ("Return to Store", "Send for Disposal", "Not Returned", "Written Off")
DECIDED_CHARGE = ("Approved", "Partly Recovered", "Recovered", "Waived")
# The not-returned PPE is paid for or forgiven: the clearance can be Cleared
SETTLED_CHARGE = ("Recovered", "Waived", "Written Off")
FINISHED = ("Cleared", "Closed")


def outstanding(d):
	"""Qty of an exit row still out (with the employee or lost)."""
	return max(flt(d.qty) - flt(d.returned_qty), 0)


class PPEExitClearance(Document):
	def insert(self, *args, **kwargs):
		# Before Frappe validates links, so an amendment never carries the cancelled original's requests
		clear_for_amendment(self)
		return super().insert(*args, **kwargs)

	def validate(self):
		validate_after_joining(self.employee, self.relieving_date, "Relieving Date")
		self.validate_items()
		self.recalculate()
		self.set_status()

	def before_update_after_submit(self):
		self.recalculate()
		self.set_status()

	def on_update_after_submit(self):
		open_charge(self)
		# Cleared or Closed by any route (a return, a write-off, recovery completing, Close)
		before = self.get_doc_before_save()
		if self.status in FINISHED and (not before or before.status != self.status):
			self.on_finished()

	def on_submit(self):
		self.recalculate()
		self.set_status()
		self.flags.ignore_permissions = True
		self.db_update_all()
		log_event(_("Exit clearance submitted"), "Holding", reference=self, remarks=_("{0} holdings").format(len(self.items)))
		open_charge(self)
		if self.status in FINISHED:
			self.on_finished()
		else:
			self.update_separation("Working")

	def before_cancel(self):
		"""Cancelling undoes what the clearance posted: unpaid recovery and the returns it received."""
		from upande_ppe.ppe_management.charges import release_recovery
		from upande_ppe.ppe_management.stock import CANCEL_IGNORED, reverse_owned_entries

		self.ignore_linked_doctypes = (*CANCEL_IGNORED, "Employee Separation", "PPE Assignment")
		release_recovery(self)
		reverse_owned_entries(self)

	def on_cancel(self):
		# Items it marked Not Returned or wrote off are back to what they were before
		for d in self.items:
			status = frappe.db.get_value("PPE Assignment Item", d.ppe_assignment_item, "holding_status")
			if d.return_outcome in ("Not Returned", "Written Off") and status in ("Lost", "Written Off"):
				set_holding_status(
					d.ppe_assignment_item,
					get_previous_holding_status(d.ppe_assignment_item, status),
					reference=self,
					event=_("Exit clearance cancelled"),
				)
		self.db_set("status", "Cancelled")
		log_event(_("Exit clearance cancelled"), "Holding", reference=self)
		self.update_separation("Open", reopen=True)

	# ── validation and totals ────────────────────────────────────────────────

	def validate_items(self):
		seen = set()
		for d in self.items:
			if d.ppe_assignment_item in seen:
				frappe.throw(_("Row {0}: the same holding is listed twice.").format(d.idx))
			seen.add(d.ppe_assignment_item)
			if self.docstatus == 0:
				h = get_holding(d.ppe_assignment_item)
				if h.employee != self.employee:
					frappe.throw(_("Row {0}: this holding belongs to another employee.").format(d.idx))
				d.ppe_assignment = h.parent

	def recalculate(self):
		full_cost = get_settings().charge_basis == "Full Cost"
		self.amount_to_recover = flt(
			sum(
				# Only the part not brought back is charged
				flt(d.issue_value if full_cost else d.remaining_value) * outstanding(d) / (flt(d.qty) or 1)
				for d in self.get_chargeable_lines()
			),
			2,
		)
		refresh_charge(self)

	def set_status(self):
		if self.docstatus == 0:
			self.status = "Draft"
		elif self.docstatus == 2:
			self.status = "Cancelled"
		elif self.closed_on:
			self.status = "Closed"
		elif cint(self.on_hold):
			self.status = "On Hold"
		else:
			open_rows = [d for d in self.items if not d.processed_on]
			not_returned = [d for d in self.items if d.return_outcome == "Not Returned"]
			if open_rows:
				started = any(flt(d.returned_qty) or d.processed_on for d in self.items)
				self.status = "Partly Returned" if started else "Pending Return"
			elif not_returned and self.charge_status not in SETTLED_CHARGE:
				# Not brought back and not yet paid for or written off
				self.status = "Pending Recovery"
			else:
				self.status = "Cleared"

	# ── cost recovery hooks (see charges.py) ─────────────────────────────────

	def get_chargeable_lines(self):
		return [d for d in self.items if d.return_outcome == "Not Returned" and cint(d.applicable_to_cost_recovery)]

	def get_charge_amount(self):
		return self.amount_to_recover

	# ── row actions ──────────────────────────────────────────────────────────

	def get_row(self, name):
		row = next((d for d in self.items if d.name == name), None)
		if not row:
			frappe.throw(_("Row {0} is not on this clearance.").format(name))
		return row

	def write_off_row(self, d, reason, check_role=True):
		if check_role:
			check_charge_approver()
		if not (reason or "").strip():
			frappe.throw(_("Give the reason for writing off {0}.").format(d.item_name))
		d.return_outcome = "Written Off"
		d.write_off_reason = reason.strip()
		d.written_off_by = frappe.session.user
		d.written_off_on = now_datetime()
		d.processed_on = d.processed_on or now_datetime()
		set_holding_status(d.ppe_assignment_item, "Written Off", reference=self, event=_("Written off"), remarks=reason)

	def close_cleaning_or_repair_line(self, d):
		"""Items still with the cleaner or repairer are collected from there."""
		for child, closed in (
			("PPE Cleaning Item", ("Returned", "Withdrawn – Unfit", "Sent for Repair")),
			("PPE Repair Item", ("Returned", "Beyond Repair")),
		):
			for line in frappe.get_all(
				child,
				filters={"ppe_assignment_item": d.ppe_assignment_item, "docstatus": 1, "line_status": ["not in", closed]},
				fields=["name", "parent", "parenttype"],
			):
				frappe.db.set_value(
					child,
					line.name,
					{
						"line_status": "Returned",
						"return_remarks": _("Collected for exit clearance {0}").format(self.name),
						"returned_on": now_datetime(),
					},
					update_modified=False,
				)
				parent = frappe.get_doc(line.parenttype, line.parent)
				if hasattr(parent, "set_status"):
					parent.set_status(update=True)
				log_event(
					_("Collected from {0} for exit").format(_(line.parenttype)),
					"Holding",
					reference=parent,
					holding=get_holding(d.ppe_assignment_item),
					remarks=self.name,
				)

	def process_outcomes(self, rows):
		"""rows: [{name, outcome, qty, remarks}] from the Receive Returned PPE pop-up. A row can come
		back over several receipts; Not Returned rows can still be brought back until the charge
		is decided."""
		if self.docstatus != 1:
			frappe.throw(_("Submit the clearance first."))
		if self.status == "Closed":
			frappe.throw(_("This clearance is closed."))
		if cint(self.on_hold):
			frappe.throw(_("This clearance is on hold. Resume it first."))
		stock_rows, picked_serials = [], {}
		for r in rows:
			r = frappe._dict(r)
			if not r.get("outcome"):
				continue
			if r.outcome not in OUTCOMES:
				frappe.throw(_("Unknown outcome {0}").format(r.outcome))
			d = self.get_row(r.name)
			late = d.return_outcome == "Not Returned"
			if d.processed_on and not late:
				frappe.throw(_("Row {0}: {1} has already been settled.").format(d.idx, d.item_name))
			if late and (self.charge_status in DECIDED_CHARGE or r.outcome == "Not Returned"):
				frappe.throw(
					_("Row {0}: {1} is already Not Returned and its charge has been decided.").format(d.idx, d.item_name)
					if self.charge_status in DECIDED_CHARGE
					else _("Row {0}: {1} is already Not Returned.").format(d.idx, d.item_name)
				)
			holding = get_holding(d.ppe_assignment_item)
			if not late and holding.holding_status not in ACTIVE_HOLDING_STATUSES:
				frappe.throw(
					_("Row {0}: {1} is already {2}.").format(d.idx, d.item_name, frappe.bold(_(holding.holding_status)))
				)
			if d.current_location in ("Cleaning", "Repair"):
				self.close_cleaning_or_repair_line(d)

			d.condition_remarks = r.get("remarks") or d.condition_remarks
			if r.outcome == "Written Off":
				self.write_off_row(d, r.get("remarks"))
				continue
			if r.outcome == "Not Returned":
				d.return_outcome = "Not Returned"
				d.processed_on = now_datetime()
				set_holding_status(d.ppe_assignment_item, "Lost", reference=self, event=_("Not returned on exit"), remarks=r.get("remarks"))
				continue
			qty = flt(r.get("qty")) or outstanding(d)
			if qty <= 0 or qty > outstanding(d):
				frappe.throw(
					_("Row {0}: {1}: receive between 1 and {2}, what is still out.").format(d.idx, d.item_name, outstanding(d))
				)
			stock_rows.append((d, r.outcome, qty, late))
			picked_serials[d.name] = r.get("serial_nos")

		if stock_rows:
			from upande_ppe.ppe_management.stock import receive_returned_items

			entries = receive_returned_items(
				self,
				self.company,
				[
					{
						"ppe_assignment_item": d.ppe_assignment_item,
						"outcome": outcome,
						"qty": qty,
						"remarks": d.condition_remarks,
						"serial_nos": picked_serials.get(d.name),
					}
					for d, outcome, qty, _late in stock_rows
				],
				return_rate=get_settings().ppe_return_rate,
			)
			for d, outcome, qty, late in stock_rows:
				d.returned_qty = flt(d.returned_qty) + qty
				d.stock_entry = entries.get(outcome)
				d.return_outcome = outcome
				if outstanding(d) <= 0:
					d.processed_on = now_datetime()
				else:
					d.processed_on = None  # the rest is still out
					if late:
						# Some of a Not Returned item came back after all: the rest is open again
						set_holding_status(
							d.ppe_assignment_item, "In Use", reference=self, event=_("Partly brought back after exit")
						)

		self.save_and_follow_up()

	def save_and_follow_up(self):
		# on_update_after_submit finishes the clearance when it becomes Cleared or Closed
		self.flags.ignore_permissions = True
		self.save()

	def on_finished(self):
		"""Cleared or Closed: stop planned checks and cleaning for the employee; update HR."""
		from upande_ppe.ppe_management.inspection_plan import cancel_planned

		for d in self.items:
			cancel_planned(d.ppe_assignment_item, _("Employee exit {0}").format(self.name))

		for roster in set(frappe.get_all("PPE Cleaning Roster Line", filters={"employee": self.employee}, pluck="parent")):
			doc = frappe.get_doc("PPE Cleaning Roster", roster)
			doc.set("lines", [line for line in doc.lines if line.employee != self.employee])
			doc.flags.ignore_permissions = True
			doc.flags.ignore_mandatory = True
			doc.save()

		if self.status == "Closed":
			open_items = [d.item_name for d in self.items if d.return_outcome == "Not Returned"]
			note = _("PPE clearance {0} was closed: {1}. Not returned: {2}. Outstanding to recover: {3}.").format(
				get_link_to_form(self.doctype, self.name),
				self.close_reason or "-",
				", ".join(open_items) or _("none"),
				frappe.format(flt(self.outstanding_amount or self.amount_to_recover), {"fieldtype": "Currency"}),
			)
			log_event(_("Exit clearance closed"), "Holding", reference=self, remarks=self.close_reason)
		else:
			note = _("PPE clearance {0} is cleared: all PPE accounted for.").format(get_link_to_form(self.doctype, self.name))
			log_event(_("Exit clearance cleared"), "Holding", reference=self)
			add_comment(self, _("All PPE accounted for."))
		self.update_separation("Completed", note=note)

	def update_separation(self, status, note=None, reopen=False):
		if not self.employee_separation:
			return
		from upande_ppe.ppe_management.boarding import update_activity

		update_activity("Employee Separation", self.employee_separation, status, self, note=note, reopen=reopen)


# ── whitelisted actions ──────────────────────────────────────────────────────


def _load(name):
	doc = frappe.get_doc("PPE Exit Clearance", name)
	doc.check_permission("write")
	return doc


@frappe.whitelist()
def receive_returned_ppe(name, rows):
	doc = _load(name)
	rows = frappe.parse_json(rows)
	doc.process_outcomes(rows)
	add_comment(
		doc,
		_("Received returned PPE: {0}").format(
			", ".join(f"{doc.get_row(r['name']).item_name} → {_(r['outcome'])}" for r in rows if r.get("outcome"))
		),
	)
	return doc.as_dict()


@frappe.whitelist()
def close_clearance(name, reason):
	"""The employee will not bring the rest back or pay for it: close the clearance. Open rows
	become Not Returned; any charge stays as it is (e.g. for the final settlement)."""
	doc = _load(name)
	if doc.docstatus != 1 or doc.status in FINISHED:
		frappe.throw(_("Only an open, submitted clearance can be closed."))
	doc.on_hold, doc.hold_reason = 0, None  # closing ends a hold
	if not (reason or "").strip():
		frappe.throw(_("Give the reason for closing."))
	rows = [{"name": d.name, "outcome": "Not Returned", "remarks": reason} for d in doc.items if not d.processed_on]
	if rows:
		doc.flags.closing = True
		for r in rows:
			d = doc.get_row(r["name"])
			d.return_outcome = "Not Returned"
			d.processed_on = now_datetime()
			d.condition_remarks = reason
			set_holding_status(d.ppe_assignment_item, "Lost", reference=doc, event=_("Not returned on exit"), remarks=reason)
	doc.close_reason = reason.strip()
	doc.closed_by = frappe.session.user
	doc.closed_on = now_datetime()
	doc.save_and_follow_up()
	add_comment(doc, _("Clearance closed: {0}").format(doc.close_reason))
	return doc.as_dict()


@frappe.whitelist()
def update_clearance_status(name, action, reason=None):
	"""Status > Hold / Resume / Re-open, as on a Purchase Order (Close: close_clearance)."""
	doc = _load(name)
	if doc.docstatus != 1:
		frappe.throw(_("Submit the clearance first."))
	reason = (reason or "").strip()
	if action == "Hold":
		if doc.status in FINISHED or cint(doc.on_hold):
			frappe.throw(_("{0} is {1}.").format(name, _(doc.status)))
		if not reason:
			frappe.throw(_("Give the reason."))
		doc.on_hold, doc.hold_reason = 1, reason
	elif action == "Resume":
		if not cint(doc.on_hold):
			frappe.throw(_("{0} is not on hold.").format(name))
		doc.on_hold, doc.hold_reason = 0, None
	elif action == "Re-open":
		if doc.status != "Closed":
			frappe.throw(_("{0} is not closed.").format(name))
		# Items it marked Not Returned stay so; they can still be brought back while their
		# charge is undecided, or the clearance closed again
		doc.closed_on = doc.closed_by = doc.close_reason = None
	else:
		frappe.throw(_("Unknown action {0}").format(action))
	doc.save_and_follow_up()
	if action == "Re-open":
		doc.update_separation("Working", note=_("PPE clearance {0} was re-opened.").format(get_link_to_form(doc.doctype, name)), reopen=True)
	log_event(_("Exit clearance {0}").format(_(action).lower()), "Holding", reference=doc, remarks=reason or None)
	add_comment(doc, _("{0}: {1}").format(_(action), reason) if reason else _(action))
	return doc.status


@frappe.whitelist()
def mark_open_not_returned(name):
	doc = _load(name)
	if cint(doc.on_hold):
		frappe.throw(_("This clearance is on hold. Resume it first."))
	if not doc.relieving_date:
		frappe.throw(_("Set the Relieving Date first."))
	waiting = cint(get_settings().exit_return_waiting_period)
	allowed_from = add_days(doc.relieving_date, waiting)
	if getdate(nowdate()) < getdate(allowed_from):
		frappe.throw(
			_("Open rows can be set to Not Returned from {0}, {1} days after the relieving date.").format(
				frappe.format(allowed_from, "Date"), waiting
			)
		)
	rows = [{"name": d.name, "outcome": "Not Returned", "remarks": _("Not brought back within the waiting period")} for d in doc.items if not d.processed_on]
	if not rows:
		frappe.throw(_("No open rows."))
	doc.process_outcomes(rows)
	add_comment(doc, _("{0} open rows set to Not Returned after the waiting period").format(len(rows)))
	return doc.as_dict()


@frappe.whitelist()
def write_off(name, row_name, reason):
	check_charge_approver()
	doc = _load(name)
	if doc.docstatus != 1:
		frappe.throw(_("Submit the clearance first."))
	d = doc.get_row(row_name)
	if d.return_outcome != "Not Returned":
		frappe.throw(_("Only Not Returned rows can be written off."))
	previous_amount = flt(doc.amount_to_recover)
	doc.write_off_row(d, reason)

	had_charge = bool(doc.charge_status)
	decided = doc.charge_status in DECIDED_CHARGE or bool(
		doc.additional_salary or doc.recovery_journal_entry or doc.full_and_final_statement
	)
	if decided:
		frappe.flags.in_ppe_write_off = True
		try:
			cancel_unrecovered(doc, reason)
		finally:
			frappe.flags.in_ppe_write_off = False
		reset_charge_decision(doc)
	doc.recalculate()
	if had_charge:
		if flt(doc.amount_to_recover) <= 0:
			doc.charge_status = "Written Off"
			doc.computed_amount = 0
		elif decided:
			# The smaller amount needs a fresh decision
			doc.charge_status = "Response Received" if doc.employee_response else "Pending Show-Cause"

	doc.save_and_follow_up()
	log_event(
		_("Exit item written off"),
		"Charge",
		reference=doc,
		holding=get_holding(d.ppe_assignment_item),
		amount=previous_amount - flt(doc.amount_to_recover),
		remarks=reason,
	)
	add_comment(doc, _("{0} written off: {1}").format(d.item_name, reason))
	return doc.as_dict()


def reset_charge_decision(doc):
	for field in (
		"approved_amount",
		"recovery_method",
		"installments",
		"first_payroll_date",
		"decision_remarks",
		"approved_by",
		"approved_on",
		"consent_form_generated_on",
		"signed_consent_form",
	):
		doc.set(field, None)
	doc.outstanding_amount = 0
	# Clear the status first so refresh_charge recomputes the amount
	doc.charge_status = None


@frappe.whitelist()
def refresh_items(name):
	from upande_ppe.ppe_management.hr_events import get_exit_rows

	doc = _load(name)
	if doc.docstatus != 0:
		frappe.throw(_("Items can only be refreshed on a draft."))
	doc.set("items", [])
	for row in get_exit_rows(doc.employee, doc.relieving_date):
		doc.append("items", row)
	doc.save()
	return doc.as_dict()


@frappe.whitelist()
def get_open_rows(name):
	doc = frappe.get_doc("PPE Exit Clearance", name)
	doc.check_permission("read")
	return [d.as_dict() for d in doc.items if not d.processed_on]
