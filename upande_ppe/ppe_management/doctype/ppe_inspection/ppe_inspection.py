# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, cint, flt, get_link_to_form, getdate, nowdate

from upande_ppe.ppe_management.doctype.ppe_inspection_template.ppe_inspection_template import (
	get_default_template,
)
from upande_ppe.ppe_management.inspection_plan import plan_next
from upande_ppe.ppe_management.utils import (
	clear_for_amendment,
	get_settings,
	validate_after_joining,
	ACTIVE_HOLDING_STATUSES,
	get_holding,
	get_previous_holding_status,
	get_reason,
	get_replacement_reasons,
	is_enabled,
	log_event,
	set_holding_status,
	validate_reason,
)

STANDARD = "Standard Check"
SCHEDULED = "Scheduled Check"
UNFIT = "Unfit – Replace"
MONITOR = "Fit – Monitor"
FIT = "Fit for Use"
# Conditions, kept few: Good, Worn Out (still usable), Damaged; plus Not Applicable (checkpoint) or
# Not Presented (whole item, Standard Check)
CRITICAL_DEFECTS = ("Damaged",)
# Holdings an inspection can be done on
INSPECTABLE = ("In Use", "Due for Replacement", "Expired")


def suggest_standard_outcome(rows):
	"""Standard Check: any item to replace is unfit; any defect, wear, cleaning or repair is monitor."""
	if any(d.action == "Replace" for d in rows):
		return UNFIT
	if any(
		d.action in ("Clean", "Repair") or d.condition in ("Worn Out", *CRITICAL_DEFECTS, "Not Presented")
		for d in rows
	):
		return MONITOR
	return FIT


def suggest_outcome(checkpoints):
	"""Replace, or a Mandatory point found Damaged, is unfit; any wear, cleaning or repair is monitor."""
	if any(d.action == "Replace" or (cint(d.critical) and d.condition in CRITICAL_DEFECTS) for d in checkpoints):
		return UNFIT
	if any(d.condition in ("Worn Out", *CRITICAL_DEFECTS) or d.action in ("Clean", "Repair") for d in checkpoints):
		return MONITOR
	return FIT


class PPEInspection(Document):
	def insert(self, *args, **kwargs):
		# Before Frappe validates links, so an amendment never carries the cancelled original's requests
		clear_for_amendment(self)
		return super().insert(*args, **kwargs)

	def validate(self):
		validate_after_joining(self.employee, self.inspection_date, "Inspected On")
		validate_after_joining(self.employee, self.scheduled_date, "Due Date")
		if self.inspection_type == STANDARD:
			self.validate_standard()
			return
		self.validate_holding()
		if self.ppe_assignment_item:  # the checklist follows the item once it is picked
			self.set_template()
			self.load_checkpoints()
		self.validate_not_early()
		self.validate_plan()
		self.set_outcome()

	def before_submit(self):
		if self.inspection_type != STANDARD and self.scheduled_date and getdate(nowdate()) < inspection_opens_on(self.scheduled_date):
			frappe.throw(
				_("This inspection is due on {0} and can be done from {1}.").format(
					frappe.format(self.scheduled_date, {"fieldtype": "Date"}),
					frappe.format(inspection_opens_on(self.scheduled_date), {"fieldtype": "Date"}),
				),
				title=_("Not Due Yet"),
			)
		missing = [
			self.meta.get_label(f) for f in ("inspection_date", "inspector", "wearing_ppe_at_inspection") if not self.get(f)
		]
		if missing:
			frappe.throw(_("Fill in {0} before submitting.").format(", ".join(_(m) for m in missing)), title=_("Incomplete"))
		# Only the checkpoints marked Mandatory must have a Condition; the rest are optional
		no_condition = [str(d.idx) for d in self.checkpoints if cint(d.critical) and not d.condition]
		if self.inspection_type != STANDARD and no_condition:
			frappe.throw(
				_("Record the Condition on the mandatory checkpoints (rows {0}) before submitting. Use Not Applicable for one that does not apply.").format(
					", ".join(no_condition)
				),
				title=_("Condition Missing"),
			)
		if self.inspection_type == STANDARD:
			self.before_submit_standard()
			return
		if not self.ppe_assignment_item:
			frappe.throw(_("Pick the item to inspect with Get Items From > PPE Assignment."), title=_("Item Needed"))
		if self.outcome in (None, "", "Draft", "Cancelled"):
			frappe.throw(_("Set the outcome before submitting."))
		holding = get_holding(self.ppe_assignment_item)
		if holding.holding_status not in ACTIVE_HOLDING_STATUSES:
			frappe.throw(_("{0} is already {1}.").format(holding.item_name, frappe.bold(_(holding.holding_status))))

	def on_submit(self):
		if self.inspection_type == STANDARD:
			self.on_submit_standard()
			return
		holding = get_holding(self.ppe_assignment_item)
		log_event(
			_("Inspected: {0}").format(_(self.outcome)),
			"Holding",
			reference=self,
			holding=holding,
			remarks=self.remarks,
		)
		if self.outcome == UNFIT:
			set_holding_status(
				self.ppe_assignment_item,
				"Due for Replacement",
				reference=self,
				event=_("Inspected unfit"),
				remarks=self.replacement_reason,
			)
			self.make_replacement(holding)
		elif self.recurrence in ("PPE Lifespan", "Template Frequency"):
			# Done: plan the next check (stops by itself at the end of the item's life)
			plan_next(
				self.ppe_assignment_item,
				after=self.inspection_date,
				recurrence=self.recurrence,
				template=self.inspection_template,
				source=self,
			)

	def before_cancel(self):
		from upande_ppe.ppe_management.stock import CANCEL_IGNORED

		self.ignore_linked_doctypes = (*CANCEL_IGNORED, "PPE Repair", "PPE Assignment")

	def on_cancel(self):
		self.cancel_replacement_draft()
		if self.inspection_type == STANDARD:
			self.on_cancel_standard()
			return
		self.replan_after_cancel()
		holding = get_holding(self.ppe_assignment_item)
		if self.outcome == UNFIT and holding.holding_status == "Due for Replacement":
			set_holding_status(
				self.ppe_assignment_item,
				get_previous_holding_status(self.ppe_assignment_item, "Due for Replacement"),
				reference=self,
				event=_("Inspection cancelled"),
			)
		log_event(_("Inspection cancelled"), "Holding", reference=self, holding=holding)

	# ── standard check: everything the employee holds ───────────────────────

	def validate_standard(self):
		self.company = frappe.db.get_value("Employee", self.employee, "company")
		for field in ("ppe_assignment", "ppe_assignment_item", "item_code", "inspection_template", "scheduled_date"):
			self.set(field, None)
		self.recurrence = "None"
		self.is_planned = 0
		self.set("checkpoints", [])
		self.replacement_reason = None
		self.mark_for_disposal = 0
		if self.docstatus == 0:
			from upande_ppe.ppe_management.utils import resolve_holding_rows

			self.set("holdings", [d for d in self.holdings if d.item_code or d.ppe_assignment_item])
			if not self.holdings:
				for row in get_holdings_to_inspect(self.employee):
					self.append("holdings", row)
			# Items picked on the form: their holding, and what it shows
			resolve_holding_rows(self.holdings, lambda d: self.employee, INSPECTABLE)
			for d in self.holdings:
				h = get_holding(d.ppe_assignment_item)
				d.update(
					{
						"item_code": h.item_code,
						"item_name": h.item_name,
						"ppe_assignment": h.parent,
						"qty": flt(h.issued_qty) - flt(h.returned_qty),
						"issue_date": h.issue_date,
						"expiry_date": h.expiry_date,
						"holding_status": h.holding_status,
					}
				)
				d.action = d.action or "None"
		seen = set()
		for d in self.holdings:
			if d.ppe_assignment_item in seen:
				frappe.throw(_("Row {0}: {1} is listed twice.").format(d.idx, d.item_name or d.item_code))
			seen.add(d.ppe_assignment_item)
			holding = get_holding(d.ppe_assignment_item)
			if holding.employee != self.employee:
				frappe.throw(_("Row {0}: {1} is not held by this employee.").format(d.idx, holding.item_name))
			if d.action == "Replace":
				if not d.replacement_reason:
					frappe.throw(
						_("Row {0}: give the Replacement Reason for {1}.").format(d.idx, holding.item_name),
						title=_("Reason Required"),
					)
				validate_reason(d.replacement_reason, _("Row {0}").format(d.idx))
			else:
				d.replacement_reason = None
				d.mark_for_disposal = 0
		# The outcome follows the items: it is what decides the replacement
		self.suggested_outcome = suggest_standard_outcome(self.holdings)
		self.outcome = self.suggested_outcome

	def before_submit_standard(self):
		if not self.holdings:
			frappe.throw(_("{0} holds no PPE to inspect.").format(self.employee_name), title=_("Nothing to Inspect"))
		for d in self.holdings:
			status = frappe.db.get_value("PPE Assignment Item", d.ppe_assignment_item, "holding_status")
			if status not in ACTIVE_HOLDING_STATUSES:
				frappe.throw(_("Row {0}: {1} is already {2}.").format(d.idx, d.item_name, frappe.bold(_(status))))

	def on_submit_standard(self):
		to_replace = []
		for d in self.holdings:
			holding = get_holding(d.ppe_assignment_item)
			log_event(
				_("Inspected: {0}").format(_(d.condition)) + (f" – {_(d.action)}" if d.action != "None" else ""),
				"Holding",
				reference=self,
				holding=holding,
				remarks=d.remarks,
			)
			if d.action == "Replace":
				set_holding_status(
					d.ppe_assignment_item, "Due for Replacement", reference=self, event=_("Inspected unfit"), remarks=d.replacement_reason
				)
				to_replace.append((d, holding))
		if to_replace:
			self.make_replacement_for(to_replace)

	def on_cancel_standard(self):
		for d in self.holdings:
			holding = get_holding(d.ppe_assignment_item)
			if d.action == "Replace" and holding.holding_status == "Due for Replacement":
				set_holding_status(
					d.ppe_assignment_item,
					get_previous_holding_status(d.ppe_assignment_item, "Due for Replacement"),
					reference=self,
					event=_("Inspection cancelled"),
				)
		log_event(_("Inspection cancelled"), "Holding", reference=self)

	def cancel_replacement_draft(self):
		if not self.replacement_assignment or not frappe.db.exists("PPE Assignment", self.replacement_assignment):
			return
		docstatus = frappe.db.get_value("PPE Assignment", self.replacement_assignment, "docstatus")
		if docstatus == 0:
			draft = self.replacement_assignment
			# Unlink first: the draft cannot be deleted while this inspection points at it
			self.db_set("replacement_assignment", None)
			frappe.delete_doc("PPE Assignment", draft, ignore_permissions=True)
		# A submitted replacement stands on its own (the employee may already have the new PPE);
		# it keeps pointing here as history and does not stop the cancel

	def make_replacement_for(self, rows):
		"""One draft Replacement assignment for every item this inspection found unfit."""
		doc = frappe.new_doc("PPE Assignment")
		doc.employee = self.employee
		doc.company = self.company
		doc.assignment_type = "Replacement"
		doc.posting_date = nowdate()
		doc.source_doctype = self.doctype
		doc.source_name = self.name
		doc.remarks = _("Drafted from inspection {0}").format(self.name)
		for d, holding in rows:
			if frappe.db.sql(
				"""select 1 from `tabPPE Assignment Item` ai join `tabPPE Assignment` a on a.name = ai.parent
				where ai.replaces = %s and a.docstatus < 2 and ai.issued_qty = 0""",
				d.ppe_assignment_item,
			):
				continue  # already being replaced elsewhere
			reason = get_reason(d.replacement_reason) or {}
			doc.append(
				"items",
				{
					"item_code": holding.item_code,
					"qty": holding.issued_qty,
					"lifespan_years": holding.lifespan_years,
					"warehouse": holding.warehouse,
					"replacement_reason": d.replacement_reason,
					"applicable_to_cost_recovery": reason.get("applicable_to_cost_recovery", 0),
					"replaces": d.ppe_assignment_item,
					# An item the employee could not present cannot be handed in
					"mark_for_disposal": 0 if d.condition == "Not Presented" else cint(d.mark_for_disposal),
					"source_inspection": self.name,
				},
			)
		if not doc.items:
			return
		doc.flags.ignore_permissions = True
		doc.flags.ignore_employee_status = True
		# Drafts for a person to finish; never block the action that raised them
		doc.flags.ignore_mandatory = True
		doc.insert()
		self.db_set("replacement_assignment", doc.name)
		log_event(
			_("Replacement drafted"),
			"Holding",
			reference=self,
			remarks=_("{0} for {1}").format(doc.name, ", ".join(h.item_name for _d, h in rows)),
		)

	# ── validation ───────────────────────────────────────────────────────────

	def validate_holding(self):
		if self.item_code and self.docstatus == 0:
			current = frappe.db.get_value("PPE Assignment Item", self.ppe_assignment_item, "item_code") if self.ppe_assignment_item else None
			if current != self.item_code:
				# The item was picked on the form: the employee's holding of it
				from upande_ppe.ppe_management.utils import find_held

				held = find_held(self.employee, self.item_code, INSPECTABLE)
				if not held:
					frappe.throw(
						_("{0} has no {1} that can be inspected.").format(frappe.bold(self.employee_name or self.employee), frappe.bold(self.item_code)),
						title=_("Not Held"),
					)
				self.ppe_assignment_item = held[0].ppe_assignment_item
		if not self.ppe_assignment_item:
			# Can be saved without the item; it is needed when the check is submitted
			self.ppe_assignment = self.item_code = None
			return
		holding = get_holding(self.ppe_assignment_item)
		self.ppe_assignment = holding.parent
		if holding.employee != self.employee:
			frappe.throw(_("{0} is not held by this employee.").format(holding.item_name))
		if not holding.issued_qty:
			frappe.throw(_("{0} has not been issued yet.").format(holding.item_name))
		self.item_code = holding.item_code
		self.company = holding.company

	def set_template(self):
		if not self.inspection_template:
			item_group = frappe.get_cached_value("Item", self.item_code, "item_group")
			self.inspection_template = get_default_template(item_group, self.item_code)
		# No template: the item is judged as a whole (load_checkpoints adds one overall check)

	def load_checkpoints(self):
		if self.checkpoints:
			return
		if not self.inspection_template:
			self.append(
				"checkpoints",
				{
					"checkpoint": _("Overall condition of the item"),
					"critical": 1,
					"guidance": _("No checklist is set for this item group; judge the item as a whole."),
					"action": "None",
				},
			)
			return
		for d in frappe.get_cached_doc("PPE Inspection Template", self.inspection_template).checkpoints:
			self.append(
				"checkpoints",
				{
					"checkpoint": d.checkpoint,
					"critical": d.critical,
					"guidance": d.guidance,
					"action": "None",
				},
			)

	def validate_not_early(self):
		"""A scheduled check is done on its Due Date, or within PPE Settings > Early Inspection
		Window of it. Before that it can be rescheduled, but no findings recorded."""
		if self.docstatus != 0 or not self.scheduled_date:
			return
		opens = inspection_opens_on(self.scheduled_date)
		if getdate(nowdate()) >= opens:
			return
		# Findings only: the inspector is filled in when the check is created, and may be planned ahead
		recorded = (
			self.wearing_ppe_at_inspection
			or any(d.condition or d.action not in (None, "", "None") or d.remarks for d in self.checkpoints)
		)
		if recorded:
			frappe.throw(
				_("This inspection is due on {0} and can be done from {1}. Until then you can only reschedule it.").format(
					frappe.format(self.scheduled_date, {"fieldtype": "Date"}), frappe.format(opens, {"fieldtype": "Date"})
				),
				title=_("Not Due Yet"),
			)
		self.inspection_date = None  # set when it is done

	def validate_plan(self):
		"""A check repeated by Template Frequency needs a template that has one."""
		if self.recurrence == "Template Frequency":
			if not self.inspection_template or not frappe.get_cached_value(
				"PPE Inspection Template", self.inspection_template, "frequency"
			):
				frappe.throw(
					_("Repeat by Template Frequency needs a template with a Frequency."),
					title=_("Frequency Required"),
				)

	def replan_after_cancel(self):
		"""Drop the check this one planned, and plan this slot again so the item is never left unplanned."""
		for name in frappe.get_all(
			"PPE Inspection",
			filters={"source_doctype": self.doctype, "source_name": self.name, "docstatus": 0, "is_planned": 1},
			pluck="name",
		):
			frappe.delete_doc("PPE Inspection", name, ignore_permissions=True, force=True)
		if self.recurrence in ("PPE Lifespan", "Template Frequency") or self.is_planned:
			slot = self.scheduled_date or self.inspection_date
			plan_next(
				self.ppe_assignment_item,
				after=add_days(slot, -1),
				recurrence=self.recurrence if self.recurrence != "None" else "PPE Lifespan",
				template=self.inspection_template,
			)

	def set_outcome(self):
		previous_suggestion = self.suggested_outcome
		self.suggested_outcome = suggest_outcome(self.checkpoints)
		if self.outcome in (None, "", "Draft") or self.outcome == previous_suggestion:
			self.outcome = self.suggested_outcome

		if self.outcome == UNFIT:
			before = self.get_doc_before_save()
			if not before or before.outcome != UNFIT:
				self.mark_for_disposal = 1
			if not self.replacement_reason:
				frappe.throw(_("Give the Replacement Reason for an unfit item."), title=_("Reason Required"))
			validate_reason(self.replacement_reason)
		else:
			self.replacement_reason = None
			self.mark_for_disposal = 0

	# ── follow-up ────────────────────────────────────────────────────────────

	def make_replacement(self, holding):
		existing = frappe.db.sql(
			"""select ai.parent from `tabPPE Assignment Item` ai
			join `tabPPE Assignment` a on a.name = ai.parent
			where ai.replaces = %s and a.docstatus < 2 and ai.issued_qty = 0 limit 1""",
			self.ppe_assignment_item,
		)
		if existing:
			self.db_set("replacement_assignment", existing[0][0])
			return
		reason = get_reason(self.replacement_reason) or {}
		doc = frappe.new_doc("PPE Assignment")
		doc.employee = self.employee
		doc.company = self.company
		doc.assignment_type = "Replacement"
		doc.posting_date = nowdate()
		doc.source_doctype = self.doctype
		doc.source_name = self.name
		doc.remarks = _("Drafted from inspection {0}").format(self.name)
		doc.append(
			"items",
			{
				"item_code": holding.item_code,
				"qty": holding.issued_qty,
				"lifespan_years": holding.lifespan_years,
				"replacement_reason": self.replacement_reason,
				"applicable_to_cost_recovery": reason.get("applicable_to_cost_recovery", 0),
				"replaces": self.ppe_assignment_item,
				"mark_for_disposal": cint(self.mark_for_disposal),
				"source_inspection": self.name,
			},
		)
		doc.flags.ignore_permissions = True
		doc.flags.ignore_employee_status = True
		# Drafts for a person to finish; never block the action that raised them
		doc.flags.ignore_mandatory = True
		doc.insert()
		self.db_set("replacement_assignment", doc.name)
		log_event(_("Replacement drafted"), "Holding", reference=self, holding=holding, remarks=doc.name)


@frappe.whitelist()
def send_for_repair(name):
	doc = frappe.get_doc("PPE Inspection", name)
	doc.check_permission("read")
	frappe.has_permission("PPE Repair", "create", throw=True)
	if doc.docstatus != 1:
		frappe.throw(_("Submit the inspection first."))
	if not is_enabled("enable_ppe_repair"):
		frappe.throw(_("PPE Repair is switched off in PPE Settings."))
	# (holding row, fault) for each item this inspection says to repair
	if doc.inspection_type == STANDARD:
		targets = [(d.ppe_assignment_item, d.remarks or _(d.condition)) for d in doc.holdings if d.action == "Repair"]
	else:
		repair_rows = [d for d in doc.checkpoints if d.action == "Repair"]
		fault = "\n".join(
			d.checkpoint + (f" – {d.remarks}" if d.remarks else "")
			for d in repair_rows
		)
		targets = [(doc.ppe_assignment_item, fault)] if repair_rows else []
	if not targets:
		frappe.throw(_("Nothing on this inspection is marked for repair."))
	if doc.ppe_repair and frappe.db.get_value("PPE Repair", doc.ppe_repair, "docstatus") in (0, 1):
		return doc.ppe_repair

	reasons = [r["reason"] for r in get_replacement_reasons()]
	reason = "Wear and Tear" if "Wear and Tear" in reasons else (reasons[0] if reasons else None)
	repair = frappe.new_doc("PPE Repair")
	repair.employee = doc.employee
	repair.company = doc.company
	repair.repair_date = nowdate()
	for row_name, fault in targets:
		holding = get_holding(row_name)
		repair.append(
			"items",
			{
				"ppe_assignment": holding.parent,
				"ppe_assignment_item": row_name,
				"item_code": holding.item_code,
				"qty": holding.issued_qty,
				"reason": reason,
				"applicable_to_cost_recovery": (get_reason(reason) or {}).get("applicable_to_cost_recovery", 0),
				"fault_description": fault,
				"source": "Inspection",
				"source_reference_type": doc.doctype,
				"source_reference": doc.name,
			},
		)
	repair.flags.ignore_permissions = True
	# Drafts for a person to finish; never block the action that raised them
	repair.flags.ignore_mandatory = True
	repair.insert()
	doc.db_set("ppe_repair", repair.name)
	log_event(_("Sent for repair"), "Holding", reference=doc, remarks=repair.name)
	return repair.name


def get_holdings_to_inspect(employee):
	from upande_ppe.ppe_management.utils import get_held_ppe

	return [
		{
			"ppe_assignment": h.ppe_assignment,
			"ppe_assignment_item": h.ppe_assignment_item,
			"item_code": h.item_code,
			"item_name": h.item_name,
			"qty": h.qty,
			"issue_date": h.issue_date,
			"expiry_date": h.expiry_date,
			"holding_status": h.holding_status,
			"action": "None",
		}
		for h in get_held_ppe(employee, INSPECTABLE)
	]


@frappe.whitelist()
def get_employee_ppe(employee):
	"""Everything the employee holds now, for a Standard Check."""
	frappe.has_permission("PPE Inspection", "create", throw=True)
	return get_holdings_to_inspect(employee)


def inspection_opens_on(scheduled_date):
	"""First day a scheduled inspection may be done (PPE Settings > Early Inspection Window)."""
	return getdate(add_days(scheduled_date, -cint(get_settings().early_inspection_days)))


@frappe.whitelist()
def find_inspector(number=None):
	"""For the inspector prompt: the active employee with this payroll (Employee Number) or
	Employee ID, or without a number the employee linked to the current login."""
	frappe.has_permission("PPE Inspection", "write", throw=True)
	fields = ["name", "employee_name", "designation"]
	number = (number or "").strip()
	if not number:
		return frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, fields, as_dict=True)
	for field in ("employee_number", "name"):
		emp = frappe.db.get_value("Employee", {field: number, "status": "Active"}, fields, as_dict=True)
		if emp:
			return emp
	return None


@frappe.whitelist()
def make_scheduled_checks(name, rows):
	"""Get Items From picked several items: one Scheduled Check each, like this one (due date,
	repeat, template), for the items after the first."""
	src = frappe.get_doc("PPE Inspection", name)
	src.check_permission("write")
	frappe.has_permission("PPE Inspection", "create", throw=True)
	made = []
	for row in frappe.parse_json(rows) if isinstance(rows, str) else rows or []:
		holding = get_holding(row)
		if holding.employee != src.employee:
			frappe.throw(_("{0} is not held by {1}.").format(holding.item_name, src.employee_name))
		doc = frappe.get_doc(
			{
				"doctype": "PPE Inspection",
				"inspection_type": "Scheduled Check",
				"employee": src.employee,
				"ppe_assignment": holding.parent,
				"ppe_assignment_item": holding.name,
				"item_code": holding.item_code,
				"scheduled_date": src.scheduled_date,
				"recurrence": src.recurrence,
			}
		)
		doc.flags.ignore_mandatory = True  # the findings come when it is done
		doc.insert()
		made.append(doc.name)
	return made


@frappe.whitelist()
def get_template_for_item(item_code):
	"""Default inspection checklist for an item (by its item group), for inspectors who may not read Items."""
	from upande_ppe.ppe_management.doctype.ppe_inspection_template.ppe_inspection_template import get_default_template

	frappe.has_permission("PPE Inspection", "write", throw=True)
	return get_default_template(frappe.db.get_value("Item", item_code, "item_group"), item_code)
