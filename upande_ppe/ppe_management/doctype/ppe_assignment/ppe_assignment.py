# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.query_builder.functions import Min, Sum
from frappe.utils import add_days, cint, date_diff, flt, get_link_to_form, getdate, now_datetime, nowdate

from upande_ppe.ppe_management.approvers import (
	DECISIONS,
	get_default_ppe_approver,
	notify_approver,
	notify_approver_change,
	notify_draft_requests,
	notify_decision,
	share_with_approver,
)
from upande_ppe.ppe_management.inspection_plan import cancel_planned, plan_next
from upande_ppe.ppe_management.charges import open_charge, refresh_charge
from upande_ppe.ppe_management.doctype.ppe_kit.ppe_kit import get_entitlements
from upande_ppe.ppe_management.doctype.ppe_kit.ppe_kit import get_kit_lines as get_merged_kit_lines
from upande_ppe.ppe_management.doctype.ppe_kit.ppe_kit import entitlement_kit, is_disposable_kit
from upande_ppe.ppe_management.utils import (
	clear_for_amendment,
	ACTIVE_HOLDING_STATUSES,
	add_comment,
	expiry_from,
	get_company_defaults,
	get_cost_center,
	get_holding,
	get_previous_holding_status,
	get_reason,
	get_settings,
	is_enabled,
	log_event,
	remaining_value,
	set_holding_status,
	validate_ppe_items,
	validate_after_joining,
	validate_reason,
)



class PPEAssignment(Document):
	def insert(self, *args, **kwargs):
		# Before Frappe validates links, so an amendment never carries the cancelled original's requests
		clear_for_amendment(
			self,
			keep=("is_opening", "source_doctype", "source_name", "bulk_ppe_assignment"),
			# what the request is for; an opening entry's issue dates and rates are its data
			keep_in_rows=("replaces", "replaces_assignment", "source_inspection", "covers")
			+ (("issue_date", "rate") if self.is_opening == "Yes" else ()),
		)
		return super().insert(*args, **kwargs)

	@property
	def is_opening_entry(self):
		return self.is_opening == "Yes"

	@property
	def is_visitor(self):
		return self.assignment_type == "Temporary Cover" and self.cover_for == "Visitor"

	@property
	def responsible_employee(self):
		"""Whose approver and cost center apply: the employee, or a visitor's host."""
		return self.host_employee if self.is_visitor else self.employee

	def set_visitor(self):
		if not self.is_visitor:
			for f in ("visitor_type", "visitor_party", "visitor_name", "visitor_id_number", "visitor_phone", "host_employee", "host_employee_name"):
				self.set(f, None)
			if self.assignment_type != "Temporary Cover":
				self.cover_for = "Employee"
			elif not self.cover_for:
				# Covers raised by the app (e.g. from a repair) are for the employee on them
				if not self.employee:
					frappe.throw(_("Choose who the cover is for: Employee or Visitor."), title=_("Cover For"))
				self.cover_for = "Employee"
			return
		settings = get_settings()
		if not cint(settings.allow_visitor_covers):
			frappe.throw(_("PPE for visitors is switched off in PPE Settings > Issue & Replacement."), title=_("Visitors Not Allowed"))
		if not self.visitor_type:
			frappe.throw(_("Choose the Visitor Type."))
		if self.visitor_type in VISITOR_PARTY_NAME:
			if not self.visitor_party:
				frappe.throw(_("Choose the {0}.").format(_(self.visitor_type)))
			# The name comes from the Customer, Supplier or Prospect picked
			self.visitor_name = (
				frappe.db.get_value(self.visitor_type, self.visitor_party, VISITOR_PARTY_NAME[self.visitor_type]) or self.visitor_party
			)
		else:
			self.visitor_party = None
		if not (self.visitor_name or "").strip():
			frappe.throw(_("Enter the visitor's name."))
		if not cint(settings.visitor_cover_approval) and (self.docstatus == 0 or getattr(self, "_action", None) == "submit"):
			# PPE Settings: visitor PPE needs no approval; it is approved when submitted
			self.approval_status = "Approved"
			self.flags.preapproved = True
		if not self.host_employee:
			frappe.throw(_("Choose the Host Employee responsible for the visitor."))
		self.employee = None
		self.employee_name = self.visitor_name.strip()

	def onload(self):
		self.set_onload("unsized_rows", unsized_rows(self) if self.docstatus == 0 else [])
		# Requests left as drafts (PPE Settings: Create as Draft) wait for the PPE Approver
		self.set_onload(
			"draft_requests",
			[
				n
				for n in (self.material_request, self.purchase_material_request)
				if n and frappe.db.get_value("Material Request", n, "docstatus") == 0
			],
		)
		self.set_onload("can_create_request", self.can_create_request())

	def can_create_request(self):
		"""Approved, PPE still to issue, and no live store request (never made, failed, cancelled)."""
		if self.docstatus != 1 or self.approval_status != "Approved" or self.is_opening_entry:
			return False
		if cint(self.on_hold) or cint(self.manually_closed):
			return False
		if self.material_request and frappe.db.get_value("Material Request", self.material_request, "docstatus") in (0, 1):
			return False
		return any(flt(d.qty) > flt(d.issued_qty) for d in self.items)

	def validate(self):
		self.set_visitor()
		if self.assignment_type == "Replacement":
			self.ppe_kit = None  # a replacement lists the items being replaced, not a kit
		self.validate_opening()
		self.set_company_defaults()
		self.set_line_warehouses()
		self.set_ppe_approver()
		self.validate_approval()
		self.validate_employee()
		self.validate_dates()
		self.validate_items()
		self.set_sizes()
		self.validate_sizes()
		self.validate_replacements()
		self.validate_cover()
		self.validate_mandatory_lines()
		self.set_approval_flags()
		self.validate_over_kit()
		refresh_charge(self)
		self.set_totals()
		self.set_status()
		if self.docstatus == 0 and self.assignment_type == "Initial Issue" and not self.employee_onboarding:
			from upande_ppe.ppe_management.boarding import open_onboarding

			self.employee_onboarding = open_onboarding(self.employee)

	def before_update_after_submit(self):
		self.set_policy_text()
		before = self.get_doc_before_save()
		if before and before.policy != self.policy:
			if self.acknowledgement_status == "Acknowledged":
				frappe.throw(
					_("The employee has already acknowledged policy {0}; it cannot be changed.").format(before.policy),
					title=_("Policy Acknowledged"),
				)
			log_event(_("Policy changed"), "Acknowledgement", reference=self, remarks=f"{before.policy or '-'} → {self.policy or '-'}")

	def on_update(self):
		if self.is_visitor and self.visitor_name:
			# Name is fetched from Employee, which a visitor's cover leaves empty; store the visitor's
			self.db_set("employee_name", self.visitor_name.strip(), update_modified=False)
		if self.docstatus == 0 and self.ppe_approver:
			share_with_approver(self)
			before = self.get_doc_before_save()
			if self.approval_status == "Open" and self.ppe_approver and not self.is_opening_entry and not self.flags.preapproved:
				if not before or not before.ppe_approver:
					notify_approver(self)
				elif before.ppe_approver != self.ppe_approver:
					notify_approver_change(self, before.ppe_approver)

	def before_submit(self):
		if self.approval_status == "Approved" and unsized_rows(self):
			frappe.throw(
				_("Sizes are still missing on this request. Ask the requester to pick them before approving."),
				title=_("Size Required"),
			)
		if self.approval_status not in DECISIONS:
			frappe.throw(
				_("Only PPE Assignments that the PPE Approver has Approved or Rejected can be submitted."),
				title=_("Approval Needed"),
			)
		# As on Leave Application: the approver submits their own decision
		if (
			not self.flags.preapproved
			and not self.is_opening_entry
			and frappe.session.user != self.ppe_approver
			and "System Manager" not in frappe.get_roles()
		):
			frappe.throw(
				_("Only the PPE Approver {0} can submit this request.").format(frappe.bold(self.ppe_approver_name or self.ppe_approver)),
				frappe.PermissionError,
			)
		if self.approval_status == "Rejected":
			return
		if not self.is_opening_entry:
			self.validate_issue_warehouse()
		for d in self.items:
			reason = get_reason(d.replacement_reason) if d.replacement_reason else None
			if reason and reason["requires_attachment"] and not d.supporting_attachment:
				frappe.throw(
					_("Row {0}: reason {1} needs a supporting attachment (e.g. police abstract or photo).").format(
						d.idx, frappe.bold(d.replacement_reason)
					),
					title=_("Attachment Required"),
				)

	def on_submit(self):
		if self.approval_status != "Rejected" and self.employee:
			from upande_ppe.ppe_management.sizes import remember_sizes

			remember_sizes(self.employee, [d.item_code for d in self.items], self)
		if self.is_opening_entry:
			self.submit_opening()
			return
		self.set_status(update=True)
		notify_decision(self)
		if self.approval_status == "Rejected":
			# Nothing will be issued, so there is nothing to acknowledge
			self.db_set("acknowledgement_status", "Not Required", update_modified=False)
			log_event(_("Assignment rejected"), "Approval", reference=self, remarks=self.approver_remarks)
			return
		log_event(
			_("Assignment approved"),
			"Approval",
			reference=self,
			qty=self.total_qty,
			remarks=", ".join(f"{d.item_name} × {flt(d.qty):g}" for d in self.items),
		)
		if self.assignment_type == "Temporary Cover" and any(not cint(d.disposable) for d in self.items):
			# Only a cover with something to bring back is "on cover"; disposables are consumed
			self.db_set("cover_status", "On Cover", update_modified=False)
		self.update_onboarding()
		if not self.flags.skip_material_request:
			self.make_material_request()
		open_charge(self)

	def before_cancel(self):
		"""Cancelling undoes what the assignment posted: unpaid recovery, its returns, then its
		issues. Documents that only point here as history never stop it."""
		from upande_ppe.ppe_management.charges import release_recovery
		from upande_ppe.ppe_management.stock import CANCEL_IGNORED, reverse_owned_entries

		self.ignore_linked_doctypes = (
			*CANCEL_IGNORED,
			"PPE Inspection",
			"PPE Repair",
			"PPE Cleaning",
			"PPE Exit Clearance",
			"PPE Assignment",
			"Bulk PPE Assignment",
		)
		release_recovery(self)
		reverse_owned_entries(self)  # returns and old-PPE collections posted from here
		if not self.is_opening_entry:
			self.reverse_issues()
		# Undoing those entries updated this assignment's lines in the database; take those values,
		# or the cancel would save the old ones back over them
		for d in self.items:
			fresh = frappe.db.get_value(
				"PPE Assignment Item",
				d.name,
				["issued_qty", "returned_qty", "amount", "rate", "issue_date", "expiry_date", "stock_entry", "holding_status", "old_item_returned"],
				as_dict=True,
			)
			if fresh:
				d.update(fresh)

	def reverse_issues(self):
		"""Cancel the issue entries for this assignment (which puts its holdings back). An entry
		that also issued PPE to other assignments cannot be split: it is named, to cancel directly."""
		from upande_ppe.ppe_management.stock import cancel_ppe_stock_entry

		entries = frappe.get_all(
			"Stock Entry Detail",
			filters={"ppe_assignment": self.name, "docstatus": 1, "parenttype": "Stock Entry"},
			pluck="parent",
			distinct=True,
		)
		shared = []
		for name in entries:
			if frappe.db.get_value("Stock Entry", name, "stock_entry_type") != "PPE Issue":
				continue
			others = frappe.db.exists(
				"Stock Entry Detail", {"parent": name, "ppe_assignment": ["not in", [self.name, ""]]}
			)
			if others:
				shared.append(name)
			else:
				cancel_ppe_stock_entry(name)
		if shared:
			frappe.throw(
				_("{0} also issued PPE on other assignments, so it cannot be cancelled from here. Cancel that stock entry directly (it puts every assignment on it back), then cancel this one.").format(
					", ".join(get_link_to_form("Stock Entry", e) for e in shared)
				),
				title=_("Shared Issue Entry"),
			)

	def on_cancel(self):
		if self.employee_onboarding:
			from upande_ppe.ppe_management.boarding import update_activity

			update_activity("Employee Onboarding", self.employee_onboarding, "Open", self, reopen=True)
		if self.is_opening_entry:
			self.cancel_opening()
			return
		for mr_name in (self.material_request, self.purchase_material_request):
			cancel_material_request(mr_name, self)
		self.set_status(update=True)
		log_event(_("Assignment cancelled"), "Approval", reference=self)

	# ── approval (the HRMS leave-approver pattern) ───────────────────────────

	def validate_issue_warehouse(self):
		"""Not needed to save a request; needed once it is approved and the store must issue it."""
		missing = [str(d.idx) for d in self.items if not (d.warehouse or self.issue_warehouse)]
		if missing:
			frappe.throw(
				_("Set the Issue Warehouse (or a warehouse on rows {0}) before approving, so the store knows where to issue from.").format(
					", ".join(missing)
				),
				title=_("Issue Warehouse Needed"),
			)

	def set_ppe_approver(self):
		# Never picked for the user: they choose from the approvers offered (and may leave it blank
		# when PPE Settings do not make it mandatory)
		if self.ppe_approver and (not self.ppe_approver_name or self.has_value_changed("ppe_approver")):
			self.ppe_approver_name = frappe.utils.get_fullname(self.ppe_approver)
		elif not self.ppe_approver:
			self.ppe_approver_name = None

	def validate_approval(self):
		if self.docstatus == 2 or self.is_opening_entry:
			return
		if (
			not self.ppe_approver
			and not cint(get_settings().ppe_approver_mandatory)
			and getattr(self, "_action", None) == "submit"
			and self.approval_status != "Rejected"
		):
			# PPE Settings: an approver is not required. With none on the request, whoever may
			# submit PPE Assignments approves it by submitting (Frappe checks the Submit right)
			self.approval_status = "Approved"
			self.flags.preapproved = True
		# Mandatory approver (PPE Settings): a draft may be saved without one, while it is being
		# filled in; it is needed to go further, and only that approver can then submit
		if (
			not self.ppe_approver
			and cint(get_settings().ppe_approver_mandatory)
			and getattr(self, "_action", None) == "submit"
			and not self.flags.preapproved
		):
			frappe.throw(
				_("Set a PPE Approver for {0}, on the Employee or on their Department.").format(
					frappe.bold(self.employee_name or self.employee)
				),
				title=_("PPE Approver Missing"),
			)
		decided = self.approval_status in DECISIONS
		changed = self.is_new() or self.has_value_changed("approval_status")
		if not (decided and changed) or self.flags.preapproved:
			return
		if frappe.session.user != self.ppe_approver and "System Manager" not in frappe.get_roles():
			frappe.throw(
				_("Only the PPE Approver {0} can approve or reject this request.").format(
					frappe.bold(self.ppe_approver_name or self.ppe_approver)
				),
				frappe.PermissionError,
			)
		if self.approval_status == "Approved" and self.employee and frappe.db.get_value("Employee", self.employee, "user_id") == frappe.session.user:
			frappe.throw(_("You cannot approve your own PPE request."), title=_("Self-approval Not Allowed"))
		if self.approval_status == "Rejected" and not (self.approver_remarks or "").strip():
			frappe.throw(_("Enter the Rejection Reason."))

	# ── defaults & validation ────────────────────────────────────────────────

	def set_company_defaults(self):
		defaults = get_company_defaults(self.company)
		if not self.issue_warehouse:
			self.issue_warehouse = defaults.get("issue_warehouse")
		if not self.cost_center or (
			self.docstatus == 0 and (self.has_value_changed("employee") or self.has_value_changed("host_employee"))
		):
			self.cost_center = get_cost_center(self.company, self.responsible_employee)
		if self.docstatus == 0 and defaults.get("ppe_policy"):
			# The assignment keeps the version that was in force when it was raised
			self.policy = self.policy or defaults.ppe_policy
		self.set_policy_text()

	def set_policy_text(self):
		"""Keep the preview in step with the chosen policy (fetch_from does not run for values set here)."""
		if not self.policy:
			self.policy_terms = None
			return
		if frappe.get_meta("Terms and Conditions").has_field("hr") and not frappe.db.get_value(
			"Terms and Conditions", self.policy, "hr"
		):
			frappe.throw(
				_("Policy {0} is not marked for HR. Tick HR on it, or pick an HR Terms and Conditions.").format(
					frappe.bold(self.policy)
				),
				title=_("Not an HR Policy"),
			)
		self.policy_terms = frappe.db.get_value("Terms and Conditions", self.policy, "terms")

	def set_line_warehouses(self):
		"""Each line may come from its own warehouse; blank lines take the Issue Warehouse."""
		per_row = cint(get_settings().warehouse_per_item_row)
		for d in self.items:
			d.warehouse = (d.warehouse if per_row else None) or self.issue_warehouse
			if not d.warehouse:
				continue
			wh = frappe.get_cached_value("Warehouse", d.warehouse, ["company", "is_group"], as_dict=True)
			if not wh or wh.company != self.company:
				frappe.throw(_("Row {0}: warehouse {1} does not belong to {2}.").format(d.idx, d.warehouse, self.company))
			if wh.is_group:
				frappe.throw(_("Row {0}: {1} is a group warehouse; pick the store itself.").format(d.idx, d.warehouse))
			if self.docstatus == 0:
				d.actual_qty = get_available_qty(d.item_code, d.warehouse)

	def validate_dates(self):
		validate_after_joining(self.employee, self.posting_date, "Posting Date")
		if self.is_opening_entry:
			for d in self.items:
				validate_after_joining(self.employee, d.issue_date, "Issue Date", _("Row {0}").format(d.idx))

	# ── opening entries (PPE issued before the system) ───────────────────────

	def validate_opening(self):
		if not self.is_opening_entry:
			# Serials of a normal assignment come from its PPE Issue entries
			if self.docstatus == 0:
				for d in self.items:
					d.serial_nos = None
			# A draft switched back from opening loses the approval an opening entry is given
			if (
				self.docstatus == 0
				and not self.is_new()
				and not self.flags.preapproved  # a visitor cover approved by PPE Settings keeps it
				and self.has_value_changed("is_opening")
			):
				self.approval_status = "Open"
			return
		if self.docstatus == 0 and not cint(get_settings().allow_opening_entries):
			frappe.throw(
				_("Opening entries are switched off in PPE Settings > Issue & Replacement."), title=_("Opening Entries Off")
			)
		# The role's own Submit right (Role Permission Manager), not rights from requests shared with an approver
		if self.docstatus == 0 and not frappe.permissions.get_role_permissions(self.meta).get("submit"):
			# Whoever may submit assignments may record what was issued before the system
			frappe.throw(_("You need Submit permission on PPE Assignment to record opening entries."), frappe.PermissionError)
		if self.assignment_type == "Temporary Cover":
			frappe.throw(_("A temporary cover cannot be an opening entry."))
		for d in self.items:
			if not d.issue_date:
				frappe.throw(_("Row {0} ({1}): enter the date it was issued.").format(d.idx, d.item_code))
			if getdate(d.issue_date) > getdate(self.posting_date):
				frappe.throw(_("Row {0}: an opening entry records PPE issued on or before the Posting Date.").format(d.idx))
		if self.docstatus == 0 or getattr(self, "_action", None) == "submit":
			from upande_ppe.ppe_management.serials import validate_opening_serials

			validate_opening_serials(self)
		# Recorded, not requested: nothing to approve, buy or issue
		self.approval_status = "Approved"
		self.flags.preapproved = True
		self.flags.skip_material_request = True

	def submit_opening(self):
		from upande_ppe.ppe_management.serials import sync_units

		today = getdate(nowdate())
		for d in self.items:
			expiry = expiry_from(d.issue_date, d.lifespan_years)
			values = {
				"issued_qty": flt(d.qty),
				"amount": flt(d.rate) * flt(d.qty),
				"expiry_date": expiry,
			}
			frappe.db.set_value("PPE Assignment Item", d.name, values, update_modified=False)
			status = "Expired" if expiry and getdate(expiry) <= today else "In Use"
			set_holding_status(
				d.name,
				status,
				reference=self,
				event=_("Opening balance"),
				remarks=_("Issued on {0}, before this system").format(frappe.format(d.issue_date, {"fieldtype": "Date"})),
			)
			sync_units(d.name, self)
			if status == "In Use" and is_enabled("auto_create_inspection_schedule"):
				plan_next(d.name, after=today, source=self)  # the next check from today, not overdue history
		self.db_set("acknowledgement_status", "Not Required", update_modified=False)
		self.reload()
		self.db_set_totals()
		self.set_status(update=True)
		log_event(_("Opening entry recorded"), "Holding", reference=self, qty=self.total_qty, amount=self.total_issued_value)

	def cancel_opening(self):
		moved = [str(d.idx) for d in self.items if d.holding_status not in ACTIVE_HOLDING_STATUSES or flt(d.returned_qty)]
		if moved:
			frappe.throw(
				_("Rows {0} have moved on since the opening entry (returned, replaced, cleaned or repaired). Reverse those first.").format(
					", ".join(moved)
				),
				title=_("Holdings Moved On"),
			)
		from upande_ppe.ppe_management.serials import remove_units

		for d in self.items:
			cancel_planned(d.name)
			remove_units(d.name, self)
			set_holding_status(d.name, None, reference=self, event=_("Opening entry cancelled"))
			frappe.db.set_value(
				"PPE Assignment Item", d.name, {"issued_qty": 0, "amount": 0, "expiry_date": None}, update_modified=False
			)
		self.set_status(update=True)
		log_event(_("Opening entry cancelled"), "Holding", reference=self)

	def validate_employee(self):
		who = self.responsible_employee
		if not who:
			frappe.throw(_("Choose the Employee."))
		emp = frappe.db.get_value("Employee", who, ["status", "company", "employee_name"], as_dict=True)
		if emp.company != self.company:
			frappe.throw(_("Employee {0} belongs to {1}.").format(who, emp.company))
		if emp.status != "Active" and self.docstatus == 0 and not self.flags.ignore_employee_status:
			frappe.throw(_("Employee {0} is {1}.").format(emp.employee_name, _(emp.status)), title=_("Inactive Employee"))

	def validate_items(self):
		validate_ppe_items(self.items)
		for d in self.items:
			if flt(d.qty) <= 0:
				frappe.throw(_("Row {0}: Qty must be more than zero.").format(d.idx))
			if flt(d.lifespan_years) < 0:
				frappe.throw(_("Row {0}: Lifespan cannot be negative.").format(d.idx))
			if d.template_item and d.item_code != d.template_item:
				if frappe.get_cached_value("Item", d.item_code, "variant_of") != d.template_item:
					frappe.throw(
						_("Row {0}: {1} is not a size of {2}.").format(d.idx, d.item_code, d.template_item)
					)

			if d.replacement_reason:
				reason = validate_reason(d.replacement_reason, _("Row {0}").format(d.idx), allow_disabled=self.docstatus == 1)
				# HR may untick a flagged reason, but never tick an unflagged one
				if cint(d.applicable_to_cost_recovery) and not reason["applicable_to_cost_recovery"]:
					frappe.throw(
						_("Row {0}: reason {1} is not applicable to cost recovery, so the line cannot be charged.").format(
							d.idx, frappe.bold(d.replacement_reason)
						),
						title=_("Not Chargeable"),
					)
			else:
				if self.assignment_type == "Replacement":
					frappe.throw(_("Row {0}: a replacement line needs a Replacement Reason.").format(d.idx))
				d.applicable_to_cost_recovery = 0

	def set_sizes(self):
		"""Sized lines still on their template take the employee's recorded size (or the size last
		issued to them); every line shows its size."""
		from upande_ppe.ppe_management.sizes import fill_sizes, is_template, line_size

		if self.docstatus == 0:
			for d in self.items:
				if is_template(d.item_code) and not d.template_item:
					d.template_item = d.item_code
			fill_sizes(self.employee, self.items)
		for d in self.items:
			d.size = line_size(d.item_code, d.size)

	def validate_sizes(self):
		"""A sized kit item arrives as its template; the size must be picked before the approver sees it.

		System-raised drafts (inspection, transfer) skip this until a person completes them."""
		if self.docstatus != 0 or self.flags.ignore_mandatory:
			return
		missing = unsized_rows(self)
		if missing:
			frappe.throw(
				_("Choose the size for:") + "<br>" + "<br>".join(missing)
				+ "<br><br>" + _("Use Choose Sizes above the items table, then save. Sizes picked here are kept for the employee's next request."),
				title=_("Size Required"),
			)

	def validate_replacements(self):
		seen = set()
		for d in self.items:
			if not d.replaces:
				continue
			if d.replaces in seen:
				frappe.throw(_("Row {0}: the same holding is being replaced twice.").format(d.idx))
			seen.add(d.replaces)
			holding = get_holding(d.replaces)
			if holding.employee != self.employee:
				frappe.throw(_("Row {0}: the holding being replaced belongs to another employee.").format(d.idx))
			d.replaces_assignment = holding.parent
			if self.docstatus == 0 and holding.holding_status not in ACTIVE_HOLDING_STATUSES:
				frappe.throw(
					_("Row {0}: {1} on {2} is already {3}.").format(
						d.idx, holding.item_name, holding.parent, frappe.bold(_(holding.holding_status))
					)
				)
			other = frappe.db.sql(
				"""select ai.parent from `tabPPE Assignment Item` ai
				join `tabPPE Assignment` a on a.name = ai.parent
				where ai.replaces = %s and a.docstatus < 2 and a.name != %s and ai.issued_qty = 0""",
				(d.replaces, self.name or ""),
			)
			if other:
				frappe.throw(
					_("Row {0}: {1} is already being replaced on {2}.").format(
						d.idx, holding.item_name, get_link_to_form("PPE Assignment", other[0][0])
					),
					title=_("Duplicate Replacement"),
				)

	def validate_cover(self):
		if self.assignment_type != "Temporary Cover":
			return
		if not any(not cint(d.disposable) for d in self.items):
			self.cover_return_date = None  # all disposable: nothing comes back
		elif not self.cover_return_date:
			frappe.throw(_("Set the Return By date: a temporary cover is expected back."))
		if self.cover_return_date and getdate(self.cover_return_date) < getdate(self.posting_date):
			frappe.throw(_("Return By cannot be before the Posting Date."))
		if self.docstatus != 0:
			return
		covered = [d.covers for d in self.items if d.covers]
		if not covered:
			return
		elsewhere = frappe.db.sql(
			"""select ai.covers, a.name from `tabPPE Assignment Item` ai
			join `tabPPE Assignment` a on a.name = ai.parent
			where ai.covers in %s and a.name != %s and a.docstatus < 2
			and a.assignment_type = 'Temporary Cover' and ifnull(a.cover_status, '') in ('', 'On Cover')""",
			(covered, self.name or ""),
			as_dict=True,
		)
		if elsewhere:
			frappe.throw(
				_("Already covered by {0}.").format(", ".join(sorted({get_link_to_form("PPE Assignment", e.name) for e in elsewhere}))),
				title=_("Duplicate Temporary Cover"),
			)

	def validate_mandatory_lines(self):
		if self.assignment_type != "Initial Issue" or not self.ppe_kit or self.docstatus != 0:
			return
		if self.is_opening_entry:
			return  # records only what the employee actually holds, which may be part of the kit
		if is_disposable_kit(self.ppe_kit):
			return  # a disposable pack has nothing mandatory
		mandatory = [
			d["template_item"] if d.get("template_item") else d["item_code"]
			for d in get_kit_lines(self.employee, self.company, entitlement_kit(self.ppe_kit))
			if d["requirement"] == "Mandatory"
		]
		present = {self.kit_key(d.item_code, d.template_item) for d in self.items}
		missing = [m for m in mandatory if m not in present]
		if missing:
			names = [frappe.get_cached_value("Item", m, "item_name") or m for m in missing]
			frappe.throw(
				_("Mandatory kit items cannot be removed from an initial issue:") + "<br>" + "<br>".join(names),
				title=_("Mandatory Items Missing"),
			)

	def kit_key(self, item_code, template_item=None):
		"""The kit item a line counts as: its template for a size, the kit item for an alternative."""
		if not hasattr(self, "_alternatives"):
			from upande_ppe.ppe_management.doctype.ppe_kit.ppe_kit import get_alternative_map

			self._alternatives = (
				get_alternative_map(frappe.get_cached_doc("Employee", self.employee), self.company, entitlement_kit(self.ppe_kit))
				if self.employee
				else {}
			)
		key = template_item or frappe.get_cached_value("Item", item_code, "variant_of") or item_code
		return self._alternatives.get(key, key)

	def set_approval_flags(self):
		"""Over-entitlement and early-replacement flags the approver sees highlighted."""
		if not self.employee:  # a visitor's cover: no kit to measure against
			for d in self.items:
				d.over_entitlement = d.early_replacement = 0
			return
		entitlements = get_entitlements(self.employee, self.company, entitlement_kit(self.ppe_kit))
		warning = flt(get_settings().early_replacement_warning)
		replaced = {d.replaces for d in self.items if d.replaces}

		held = {}
		for h in frappe.db.sql(
			"""select ai.name, ai.item_code, ai.issued_qty - ai.returned_qty as issued_qty, i.variant_of
			from `tabPPE Assignment Item` ai
			join `tabPPE Assignment` a on a.name = ai.parent
			join `tabItem` i on i.name = ai.item_code
			where a.employee = %s and a.docstatus = 1 and a.name != %s
			and ai.holding_status in %s""",
			(self.employee, self.name or "", ACTIVE_HOLDING_STATUSES),
			as_dict=True,
		):
			if h.name in replaced:
				continue
			key = self.kit_key(h.item_code)
			held[key] = held.get(key, 0) + flt(h.issued_qty)

		requested = {}
		for d in self.items:
			key = self.kit_key(d.item_code, d.template_item)
			requested[key] = requested.get(key, 0) + flt(d.qty)

		for d in self.items:
			key = self.kit_key(d.item_code, d.template_item)
			d.entitled_qty = entitlements.get(key, entitlements.get(d.item_code, 0))
			d.held_qty = held.get(key, 0)
			d.over_entitlement = 1 if d.held_qty + requested[key] > flt(d.entitled_qty) else 0
			if cint(d.disposable):
				d.over_entitlement = 0  # a consumable, used up on issue: not measured against the kit
			if d.covers:
				d.over_entitlement = 0  # stands in for an item still held, now in repair
			d.early_replacement = 0
			d.life_used_percent = 0
			if d.replaces:
				old = get_holding(d.replaces)
				if old.issue_date and old.expiry_date and date_diff(old.expiry_date, old.issue_date) > 0:
					used = date_diff(self.posting_date, old.issue_date) / date_diff(old.expiry_date, old.issue_date) * 100
					d.life_used_percent = max(0, min(100, flt(used, 1)))
					d.early_replacement = 1 if d.life_used_percent < warning else 0

	def validate_over_kit(self):
		"""PPE Settings > Allow Requests Over the Kit and its allowance decide whether an over-kit
		request can go to the approver at all."""
		if self.docstatus != 0 or self.is_opening_entry or self.assignment_type == "Temporary Cover":
			return
		settings = get_settings()
		allowance = flt(settings.over_kit_allowance)
		limit_on = cint(settings.allow_over_kit) and allowance > 0
		if cint(settings.allow_over_kit) and not limit_on:
			return
		requested, lines = {}, {}
		for d in self.items:
			if cint(d.disposable):
				continue  # consumables are not held, so not measured against the kit
			key = self.kit_key(d.item_code, d.template_item)
			requested[key] = requested.get(key, 0) + flt(d.qty)
			lines.setdefault(key, d)
		blocked = []
		for key, d in lines.items():
			if not d.over_entitlement:
				continue
			would_hold = flt(d.held_qty) + requested[key]
			cap = flt(d.entitled_qty) * (1 + allowance / 100) if limit_on else flt(d.entitled_qty)
			if would_hold > cap + 0.0001:
				blocked.append(
					_("{0}: would hold {1}; the kit allows {2}{3}.").format(
						frappe.bold(d.item_name or d.item_code),
						f"{would_hold:g}",
						f"{flt(d.entitled_qty):g}",
						_(" (up to {0} with the {1}% allowance)").format(f"{cap:g}", f"{allowance:g}") if limit_on else "",
					)
				)
		if blocked:
			frappe.throw(
				"<br>".join(blocked)
				+ "<br><br>"
				+ _("For a worn, lost or damaged item, raise a Replacement instead, so the old item is accounted for."),
				title=_("More Than the PPE Kit Allows"),
			)

	def set_totals(self):
		self.total_qty = sum(flt(d.qty) for d in self.items)
		self.total_issued_value = sum(flt(d.amount) for d in self.items)
		issued = sum(min(flt(d.issued_qty), flt(d.qty)) for d in self.items)
		self.per_issued = flt(issued / self.total_qty * 100, 2) if self.total_qty else 0
		handed_out = sum(flt(d.issued_qty) for d in self.items if not cint(d.disposable))  # disposables never come back
		self.per_returned = flt(sum(flt(d.returned_qty) for d in self.items) / handed_out * 100, 2) if handed_out else 0

	def db_set_totals(self):
		"""After stock moves on a submitted assignment: totals and the progress bars."""
		self.set_totals()
		self.db_set(
			{"total_issued_value": self.total_issued_value, "per_issued": self.per_issued, "per_returned": self.per_returned},
			update_modified=False,
		)
		self.update_onboarding()

	def update_onboarding(self):
		"""The onboarding's PPE activity: Working once approved, Completed once fully issued."""
		if not self.employee_onboarding or self.docstatus != 1 or self.approval_status == "Rejected":
			return
		from upande_ppe.ppe_management.boarding import update_activity

		done = flt(self.per_issued) >= 100
		update_activity(
			"Employee Onboarding",
			self.employee_onboarding,
			"Completed" if done else "Working",
			self,
			note=_("PPE: {0} is {1} ({2}% issued).").format(
				get_link_to_form(self.doctype, self.name), _(self.status), flt(self.per_issued)
			),
		)

	def set_status(self, update=False):
		if self.docstatus == 2:
			status = "Cancelled"
		elif self.docstatus == 0:
			status = "Pending Approval" if self.ppe_approver and self.approval_status == "Open" else "Draft"
		elif self.approval_status == "Rejected":
			status = "Rejected"
		elif cint(self.manually_closed):
			status = "Closed"
		elif cint(self.on_hold):
			status = "On Hold"
		else:
			issued = [flt(d.issued_qty) for d in self.items]
			if not any(issued):
				status = "Approved"
			elif any(flt(d.issued_qty) < flt(d.qty) for d in self.items):
				status = "Partly Issued"
			elif all(d.holding_status in CLOSED for d in self.items):
				status = "Closed"
			else:
				status = "Issued"
		if update:
			self.db_set("status", status, update_modified=False)
		else:
			self.status = status

	# ── cost recovery hooks (see charges.py) ─────────────────────────────────

	def get_chargeable_lines(self):
		return [d for d in self.items if cint(d.applicable_to_cost_recovery)]

	def get_charge_amount(self):
		"""Issue value of the replaced items, scaled by remaining life if Charge Basis says so."""
		basis = get_settings().charge_basis
		total = 0.0
		for d in self.get_chargeable_lines():
			if not d.replaces:
				continue
			old = get_holding(d.replaces)
			value = flt(old.amount) / flt(old.issued_qty or 1) * flt(d.qty) if old.issued_qty else 0
			if basis == "Remaining Life Value":
				value = remaining_value(value, old.issue_date, old.expiry_date, self.posting_date)
			total += value
		return total

	# ── stock ────────────────────────────────────────────────────────────────

	def remember_request_followup(self):
		"""The approver's Submit cannot return anything to the form: keep what the Material Request
		still needs for a few minutes, for the form to ask right after the submit."""
		frappe.cache.set_value(
			f"ppe_request_followup:{self.name}",
			{"request_fields": self.flags.request_fields, "request_error": self.flags.request_error},
			expires_in_sec=600,
		)

	def make_material_request(self, values=None, action=None):
		"""On approval (or Create > Material Request). Never undoes the approval: when the request
		needs fields PPE cannot fill, they are kept on flags.request_fields for the user to give;
		any other error is logged and reported."""
		from upande_ppe.ppe_management.stock import RequestFieldsNeeded, make_material_requests

		frappe.db.savepoint("ppe_assignment_request")
		try:
			mr, purchase_mr = make_material_requests([self], values=values, action=action)
		except RequestFieldsNeeded as e:
			frappe.db.rollback(save_point="ppe_assignment_request")
			self.flags.request_fields = e.fields
			self.remember_request_followup()
			if values is None:
				add_comment(
					self,
					_("The Material Request was not created: it needs {0}. Use Create > Material Request to fill them in.").format(
						", ".join(f["label"] for f in e.fields)
					),
				)
			return None
		except Exception as e:
			if values is not None:
				raise  # asked for by hand: show the error as it is
			frappe.db.rollback(save_point="ppe_assignment_request")
			frappe.clear_messages()
			frappe.log_error(title=_("PPE Assignment {0}: Material Request failed").format(self.name))
			self.flags.request_error = frappe.utils.strip_html(str(e)) or repr(e)
			self.remember_request_followup()
			add_comment(self, _("The Material Request could not be created: {0}").format(self.flags.request_error))
			return None
		self.db_set({"material_request": mr, "purchase_material_request": purchase_mr})
		for name, event in ((mr, _("Material Request raised")), (purchase_mr, _("Purchase request raised for shortage"))):
			if name:
				draft = frappe.db.get_value("Material Request", name, "docstatus") == 0
				log_event(event + (_(" (draft, for the PPE Approver to submit)") if draft else ""), "Stock", reference=self, remarks=name)
		notify_draft_requests([self], [mr, purchase_mr])


def unsized_rows(doc):
	from upande_ppe.ppe_management.utils import item_label

	return [
		_("Row {0}: {1}").format(d.idx, item_label(d.item_code))
		for d in doc.items
		if frappe.get_cached_value("Item", d.item_code, "has_variants")
	]


CLOSED = ("Replaced", "Lost", "Returned", "Returned to Stock", "Written Off", "Disposed", "Consumed")
# Visitor Type -> the field holding that record's name
VISITOR_PARTY_NAME = {"Customer": "customer_name", "Supplier": "supplier_name", "Prospect": "company_name"}


def get_kit_lines(employee, company, kit=None):
	# No employee (a visitor's cover): only the kit chosen
	return get_merged_kit_lines(frappe.get_cached_doc("Employee", employee) if employee else None, company, kit)[2]


@frappe.whitelist()
def change_kit(name, kit, reason=None):
	"""Actions > Change Kit on a saved draft: another kit's items replace the lines, and the
	change is recorded on the assignment's activity."""
	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("write")
	if doc.docstatus != 0:
		frappe.throw(_("The kit can only be changed before the request is submitted."))
	if doc.assignment_type == "Replacement":
		frappe.throw(_("A replacement does not use a kit; it lists the items being replaced."))
	if not frappe.db.get_value("PPE Kit", {"name": kit, "company": doc.company, "enabled": 1}):
		frappe.throw(_("{0} is not an enabled PPE Kit of {1}.").format(kit, doc.company))

	previous = doc.ppe_kit
	chosen = {d.template_item: d.item_code for d in doc.items if d.template_item}  # sizes already picked
	doc.ppe_kit = kit
	doc.items = []
	for line in get_kit_lines(doc.employee, doc.company, kit):
		doc.append(
			"items",
			{
				"warehouse": doc.issue_warehouse,
				"item_code": chosen.get(line["template_item"]) or line["item_code"] if line["template_item"] else line["item_code"],
				"template_item": line["template_item"],
				"qty": line["qty"],
				"entitled_qty": line["entitled_qty"],
				"requirement": line["requirement"],
				"lifespan_years": line["lifespan_years"],
				"disposable": line.get("disposable", 0),
			},
		)
	doc.save()
	reason = (reason or "").strip()
	add_comment(
		doc,
		_("PPE Kit changed from {0} to {1}. Reason: {2}").format(previous or _("none"), kit, reason)
		if reason
		else _("PPE Kit changed from {0} to {1}.").format(previous or _("none"), kit),
	)
	return doc.name


def cancel_material_request(name, assignment):
	docstatus = frappe.db.get_value("Material Request", name, "docstatus") if name else None
	if docstatus not in (0, 1):
		return
	mr = frappe.get_doc("Material Request", name)
	# A consolidated (bulk) request serves other employees too; leave it alone
	others = {d.ppe_assignment for d in mr.items if d.get("ppe_assignment")} - {assignment.name}
	if others:
		return
	if docstatus == 0:
		frappe.delete_doc("Material Request", name, ignore_permissions=True, force=True)
		return
	from upande_ppe.ppe_management.stock import PPE_DOCTYPES

	mr.flags.ignore_permissions = True
	mr.ignore_linked_doctypes = PPE_DOCTYPES
	mr.cancel()


# ── issue sync (called from the Stock Entry hooks) ───────────────────────────


def aggregate_issues(row_name):
	sed = frappe.qb.DocType("Stock Entry Detail")
	se = frappe.qb.DocType("Stock Entry")
	res = (
		frappe.qb.from_(sed)
		.join(se)
		.on(sed.parent == se.name)
		.select(Sum(sed.transfer_qty).as_("qty"), Sum(sed.amount).as_("amount"), Min(se.posting_date).as_("first_date"))
		.where((sed.ppe_assignment_item == row_name) & (se.docstatus == 1) & (se.stock_entry_type == "PPE Issue"))
	).run(as_dict=True)[0]
	first_se = None
	if res.qty:
		first_se = frappe.db.sql(
			"""select se.name from `tabStock Entry` se join `tabStock Entry Detail` sed on sed.parent = se.name
			where sed.ppe_assignment_item = %s and se.docstatus = 1 and se.stock_entry_type = 'PPE Issue'
			order by se.posting_date, se.posting_time, se.creation limit 1""",
			row_name,
		)[0][0]
	return frappe._dict(qty=flt(res.qty), amount=flt(res.amount), first_date=res.first_date, first_se=first_se)


def sync_issue(se, cancelled=False):
	from upande_ppe.ppe_management.serials import issued_serials

	if not cancelled:
		from upande_ppe.ppe_management.utils import apply_size_change

		for d in se.items:
			if d.get("ppe_assignment_item"):
				current = frappe.db.get_value("PPE Assignment Item", d.ppe_assignment_item, "item_code")
				if current and current != d.item_code:
					apply_size_change(d.ppe_assignment_item, d.item_code, se, _("Changed at the store when issuing"))

	by_assignment = {}
	for d in se.items:
		if d.get("ppe_assignment_item"):
			by_assignment.setdefault(d.ppe_assignment, set()).add(d.ppe_assignment_item)

	for assignment, row_names in by_assignment.items():
		doc = frappe.get_doc("PPE Assignment", assignment)
		newly, reversed_rows, topped_up = [], [], []
		for row in doc.items:
			if row.name not in row_names:
				continue
			agg = aggregate_issues(row.name)
			was_issued = flt(row.issued_qty) > 0
			values = {
				"issued_qty": agg.qty,
				"serial_nos": issued_serials(row.name),
				"amount": agg.amount,
				"rate": flt(agg.amount / agg.qty, 4) if agg.qty else 0,
			}
			if agg.qty > 0:
				# Always point at the earliest live entry, so cancelling it is never blocked by this row
				values.update(
					issue_date=agg.first_date,
					expiry_date=expiry_from(agg.first_date, row.lifespan_years),
					stock_entry=agg.first_se,
				)
				if not was_issued:
					newly.append(row)
				elif agg.qty != flt(row.issued_qty):
					topped_up.append((row, flt(row.issued_qty), agg.qty))
			elif was_issued:
				values.update(issue_date=None, expiry_date=None, stock_entry=None)
				reversed_rows.append(row)
			frappe.db.set_value("PPE Assignment Item", row.name, values, update_modified=False)
			row.update(values)

		for row in newly:
			if cint(row.disposable):
				# Worn once and never collected back: nothing to return, inspect or clear on exit
				set_holding_status(
					row.name, "Consumed", reference=se, event=_("Issued (disposable)"), remarks=_("Issued from {0}").format(se.name)
				)
				handle_replaced_holding(doc, row, se)
				continue
			set_holding_status(row.name, "In Use", reference=se, event=_("Issued"), remarks=_("Issued from {0}").format(se.name))
			handle_replaced_holding(doc, row, se)
			# A temporary cover is not inspected on a plan unless the employee keeps it
			if is_enabled("auto_create_inspection_schedule") and doc.assignment_type != "Temporary Cover":
				plan_next(row.name, source=se)  # first check, at a share of its lifespan
		for row, before, after in topped_up:
			log_event(
				_("Issued qty changed"),
				"Stock",
				reference=se,
				holding=get_holding(row.name),
				remarks=_("{0} → {1}").format(before, after),
			)
		for row in reversed_rows:
			reverse_issue(doc, row, se)
		# A unit record for each serial no now on the line (or off it, when an issue is cancelled)
		from upande_ppe.ppe_management.serials import sync_units

		for row_name in row_names:
			sync_units(row_name, se)

		doc.reload()
		doc.db_set_totals()
		doc.set_status(update=True)

		if newly and not cancelled:
			set_acknowledgement_due_date(doc)
			acknowledge_from_biometric(doc, se)


def handle_replaced_holding(doc, row, se):
	"""Close the old holding a newly issued row replaces. One expected back stays Replaced until
	it is collected: on the collection form that opens after the issue, or Return of Old PPE."""
	if not row.replaces:
		return
	old = get_holding(row.replaces)
	if old.holding_status not in ACTIVE_HOLDING_STATUSES:
		return  # already dealt with through Return of Old PPE, before the issue
	reason = get_reason(row.replacement_reason) or {}
	expected_back = cint(row.mark_for_disposal) or reason.get("requires_old_item_return")
	status = "Replaced" if expected_back else "Lost"
	set_holding_status(
		row.replaces,
		status,
		reference=doc,
		event=_("Replaced") if status == "Replaced" else _("Replaced – old item not returned"),
		remarks=_("Reason: {0}").format(row.replacement_reason or "-"),
	)


def reverse_issue(doc, row, se):
	set_holding_status(row.name, "", reference=se, event=_("Issue reversed"), remarks=_("{0} cancelled").format(se.name))

	cancel_planned(row.name, _("Issue reversed"))

	if not row.replaces:
		return
	old = get_holding(row.replaces)
	drop_draft_collection(row.replaces)
	collection = frappe.db.sql(
		"""select se.name, sed.name as detail from `tabStock Entry` se
		join `tabStock Entry Detail` sed on sed.parent = se.name
		where se.docstatus = 1 and se.stock_entry_type = 'PPE Disposal Collection'
		and sed.ppe_document = %s and sed.ppe_assignment_item = %s""",
		(doc.name, row.replaces),
		as_dict=True,
	)
	if collection:
		if frappe.db.exists("PPE Disposal Item", {"collection_detail": collection[0].detail, "docstatus": 1}):
			frappe.throw(
				_("The old {0} has already been disposed of, so this issue cannot be reversed.").format(old.item_name)
			)
		from upande_ppe.ppe_management.stock import cancel_ppe_stock_entry

		cancel_ppe_stock_entry(collection[0].name)
	if old.holding_status in ("Replaced", "Lost", "Returned") and (
		frappe.db.get_value("PPE Assignment Item", row.replaces, "closing_document") == doc.name
	):
		previous = get_previous_holding_status(row.replaces, old.holding_status)
		set_holding_status(row.replaces, previous, reference=se, event=_("Replacement reversed"))


def draft_collections(holdings):
	"""Draft PPE Disposal Collection / Return lines waiting on these old holdings."""
	if not holdings:
		return []
	return frappe.db.sql(
		"""select se.name, sed.name as detail from `tabStock Entry` se
		join `tabStock Entry Detail` sed on sed.parent = se.name
		where se.docstatus = 0 and se.stock_entry_type in ('PPE Disposal Collection', 'PPE Return')
		and sed.ppe_assignment_item in %(holdings)s""",
		{"holdings": list(holdings)},
		as_dict=True,
	)


def drop_draft_collection(holding):
	"""The replacement was reversed: take the old item off its draft collection."""
	for line in draft_collections([holding]):
		se = frappe.get_doc("Stock Entry", line.name)
		se.items = [d for d in se.items if d.name != line.detail]
		se.flags.ignore_permissions = True
		if se.items:
			se.save()
		else:
			frappe.delete_doc("Stock Entry", se.name, ignore_permissions=True, force=True)


@frappe.whitelist()
def make_old_ppe_collection(stock_entry):
	"""After a PPE Issue: a draft PPE Disposal Collection for the old items it replaced that are
	expected back, for the store keeper to check against what was handed in and submit."""
	from upande_ppe.ppe_management.stock import new_return_entry

	frappe.has_permission("Stock Entry", "create", throw=True)
	new_rows = frappe.get_all(
		"Stock Entry Detail",
		filters={"parent": stock_entry, "docstatus": 1, "ppe_assignment_item": ["is", "set"]},
		pluck="ppe_assignment_item",
	)
	lines = frappe.get_all(
		"PPE Assignment Item",
		filters={"name": ["in", new_rows or [""]], "replaces": ["is", "set"]},
		fields=["parent", "replaces", "source_inspection"],
	)
	pending = [l for l in lines if get_holding(l.replaces).holding_status == "Replaced"]
	if not pending or not get_company_defaults(frappe.db.get_value("Stock Entry", stock_entry, "company")).get("disposal_warehouse"):
		return None
	return new_return_entry(
		"Send for Disposal",
		[
			{
				"reference": frappe.get_doc("PPE Assignment", l.parent),
				"ppe_assignment_item": l.replaces,
				"ppe_inspection": l.source_inspection,
			}
			for l in pending
		],
	)


# ── acknowledgement ──────────────────────────────────────────────────────────


def set_acknowledgement_due_date(doc):
	settings = get_settings()
	if doc.acknowledgement_status != "Pending" or doc.acknowledgement_due_date:
		return
	if settings.acknowledgement_timing == "After Issue":
		doc.db_set(
			"acknowledgement_due_date",
			add_days(getdate(), cint(settings.acknowledgement_window_days)),
			update_modified=False,
		)


def acknowledge_from_biometric(doc, se):
	if not is_enabled("enable_biometric_acknowledgement") or doc.acknowledgement_status == "Acknowledged":
		return
	if se.get("biometric_status") == "Verified" and se.get("bio_employee") == doc.employee:
		apply_acknowledgement(
			doc,
			"Biometric",
			biometric_reference=se.get("matched_biometric_log"),
			remarks=_("Verified punch on {0}").format(se.name),
		)


def apply_acknowledgement(doc, method, signed_copy=None, signature=None, biometric_reference=None, remarks=None):
	doc.db_set(
		{
			"acknowledgement_status": "Acknowledged",
			"acknowledgement_method": method,
			"acknowledged_on": now_datetime(),
			"acknowledged_by": frappe.session.user,
			"signed_copy": signed_copy,
			"signature": signature,
			"biometric_reference": biometric_reference,
			"refusal_reason": None,
		}
	)
	log_event(
		_("Acknowledged ({0})").format(_(method)),
		"Acknowledgement",
		reference=doc,
		remarks=" ".join(filter(None, [_("Policy: {0}").format(doc.policy) if doc.policy else None, remarks])),
	)
	add_comment(doc, _("PPE acknowledged by {0} ({1})").format(doc.employee_name, _(method)))


@frappe.whitelist()
def record_acknowledgement(name, method, signed_copy=None, signature=None):
	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("write")
	if doc.docstatus != 1:
		frappe.throw(_("Submit the assignment before recording the acknowledgement."))
	if doc.acknowledgement_status == "Acknowledged":
		frappe.throw(_("Already acknowledged on {0}.").format(frappe.format(doc.acknowledged_on, "Datetime")))
	if method == "Printed and Signed" and not signed_copy:
		frappe.throw(_("Attach the scanned, signed acknowledgement form."))
	if method == "On-screen Signature" and not signature:
		frappe.throw(_("The employee must sign on screen."))
	if method not in ("Printed and Signed", "On-screen Signature"):
		frappe.throw(_("Biometric acknowledgement is recorded automatically from the verified PPE Issue stock entry."))
	apply_acknowledgement(doc, method, signed_copy=signed_copy, signature=signature)
	from upande_ppe.ppe_management.utils import attach_evidence

	attach_evidence(doc, signed_copy, "signed_copy")
	return doc.reload()


@frappe.whitelist()
def record_response(name, response, method, signed_copy=None, signature=None, concerns=None):
	"""Acknowledgement > Record Response: the employee accepts the PPE, or raises concerns (a
	refusal). Either way the signed form or on-screen signature is the evidence."""
	if response == "Accepts the PPE":
		return record_acknowledgement(name, method, signed_copy=signed_copy, signature=signature)
	if response != "Raises Concerns":
		frappe.throw(_("Choose the employee's response."))
	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("write")
	if doc.docstatus != 1:
		frappe.throw(_("Submit the assignment before recording the employee's response."))
	if doc.acknowledgement_status == "Acknowledged":
		frappe.throw(_("Already acknowledged on {0}.").format(frappe.format(doc.acknowledged_on, "Datetime")))
	if method == "Printed and Signed" and not signed_copy:
		frappe.throw(_("Attach the form the employee signed with their concerns."))
	if method == "On-screen Signature" and not signature:
		frappe.throw(_("The employee must sign on screen."))
	values = {"acknowledgement_method": method}
	if signed_copy:
		values["signed_copy"] = signed_copy
	if signature:
		values["signature"] = signature
	doc.db_set(values)
	record_refusal(name, concerns)
	from upande_ppe.ppe_management.utils import attach_evidence

	attach_evidence(doc, signed_copy, "signed_copy")
	return frappe.get_doc("PPE Assignment", name)


@frappe.whitelist()
def record_refusal(name, reason):
	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("write")
	if not (reason or "").strip():
		frappe.throw(_("Write down the employee's concerns."))
	doc.db_set({"acknowledgement_status": "Refused", "refusal_reason": reason.strip()})
	log_event(_("Acknowledgement refused"), "Acknowledgement", reference=doc, remarks=reason)
	add_comment(doc, _("Employee refused to acknowledge: {0}").format(reason))
	return doc.reload()


@frappe.whitelist()
def get_resizable_lines(name):
	"""The not-yet-issued lines that come in other sizes, each with those sizes and their stock."""
	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("read")
	out = []
	for d in doc.items:
		if flt(d.issued_qty) > 0:
			continue
		sizes = size_options(doc, d)
		if sizes:
			out.append({"name": d.name, "idx": d.idx, "item_code": d.item_code, "item_name": d.item_name, "sizes": sizes})
	return out


def size_options(doc, d):
	"""Other sizes of a line, with stock in its warehouse."""
	from upande_ppe.ppe_management.sizes import size_label
	from upande_ppe.ppe_management.utils import item_template

	template = d.template_item or item_template(d.item_code)
	if not template:
		return []
	warehouse = d.warehouse or doc.issue_warehouse
	out = []
	for v in frappe.get_all("Item", filters={"variant_of": template, "disabled": 0}, fields=["name", "item_name"], order_by="name"):
		if v.name == d.item_code:
			continue
		v.actual_qty = flt(frappe.db.get_value("Bin", {"item_code": v.name, "warehouse": warehouse}, "actual_qty")) if warehouse else 0
		v.size = size_label(v.name)
		out.append(v)
	return out


@frappe.whitelist()
def change_size(name, row, item_code, reason=None):
	"""Another size of the same approved item, e.g. it did not fit at the store. No re-approval."""
	from upande_ppe.ppe_management.utils import apply_size_change, is_other_size

	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("write")
	if doc.docstatus != 1 or doc.approval_status != "Approved":
		frappe.throw(_("Only an approved assignment can change size this way; edit a draft directly."))
	d = next((x for x in doc.items if x.name == row), None)
	if not d:
		frappe.throw(_("Line not found."))
	if flt(d.issued_qty) > 0:
		frappe.throw(_("{0} has already been issued. Return it and issue the other size instead.").format(d.item_name))
	if not is_other_size(d.item_code, item_code):
		frappe.throw(_("{0} is not another size of {1}.").format(item_code, d.item_name))
	apply_size_change(d.name, item_code, doc, (reason or "").strip() or None)
	# A draft store request follows; a submitted one is matched when the store issues
	for mr in (doc.material_request,):
		if mr and frappe.db.get_value("Material Request", mr, "docstatus") == 0:
			mri = frappe.db.get_value("Material Request Item", {"parent": mr, "ppe_assignment_item": d.name}, "name")
			if mri:
				frappe.db.set_value(
					"Material Request Item",
					mri,
					{"item_code": item_code, "item_name": frappe.get_cached_value("Item", item_code, "item_name")},
				)
	return doc.name


@frappe.whitelist()
def get_alternative_lines(name):
	"""Lines not yet issued whose kit item has alternatives, each with them (and their sizes)."""
	from upande_ppe.ppe_management.doctype.ppe_kit.ppe_kit import get_alternative_map

	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("read")
	if not doc.employee:
		return []
	alts = get_alternative_map(frappe.get_cached_doc("Employee", doc.employee), doc.company, doc.ppe_kit)
	by_kit_item = {}
	for alt, kit_item in alts.items():
		by_kit_item.setdefault(kit_item, []).append(alt)
	out = []
	for d in doc.items:
		if flt(d.issued_qty) > 0:
			continue
		kit_item = d.alternative_for or doc.kit_key(d.item_code, d.template_item)
		options = [kit_item, *by_kit_item.get(kit_item, [])] if by_kit_item.get(kit_item) else []
		choices = []
		for code in options:
			sizes = frappe.get_all("Item", filters={"variant_of": code, "disabled": 0}, pluck="name", order_by="name")
			for c in sizes or [code]:
				if c != d.item_code:
					choices.append({"item_code": c, "item_name": frappe.get_cached_value("Item", c, "item_name"), "kit_item": kit_item, "is_alternative": code != kit_item})
		if choices:
			out.append({"name": d.name, "idx": d.idx, "item_code": d.item_code, "item_name": d.item_name, "kit_item": kit_item, "choices": choices})
	return out


@frappe.whitelist()
def use_alternative(name, row, item_code, reason=None):
	"""Issue an alternative the kit allows (or go back to the kit item) on a line not yet issued.
	An approved request needs no new approval: the kit already allows it. The change is logged."""
	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("write")
	if doc.docstatus == 2:
		frappe.throw(_("This request is cancelled."))
	allowed = {c["item_code"]: c for line in get_alternative_lines(name) if line["name"] == row for c in line["choices"]}
	if item_code not in allowed:
		frappe.throw(_("{0} is not an alternative the kit allows for this line.").format(item_code))
	d = next(x for x in doc.items if x.name == row)
	choice = allowed[item_code]
	before = d.item_name or d.item_code
	values = {
		"item_code": item_code,
		"item_name": choice["item_name"],
		"template_item": frappe.get_cached_value("Item", item_code, "variant_of") or None,
		"alternative_for": choice["kit_item"] if choice["is_alternative"] else None,
	}
	if doc.docstatus == 0:
		d.update(values)
		doc.save()
	else:
		frappe.db.set_value("PPE Assignment Item", d.name, values, update_modified=False)
		for mr in (doc.material_request,):
			if mr and frappe.db.get_value("Material Request", mr, "docstatus") == 0:
				mri = frappe.db.get_value("Material Request Item", {"parent": mr, "ppe_assignment_item": d.name}, "name")
				if mri:
					frappe.db.set_value("Material Request Item", mri, {"item_code": item_code, "item_name": choice["item_name"]})
	text = _("Alternative item: {0} → {1}").format(before, choice["item_name"]) + (f" ({reason.strip()})" if (reason or "").strip() else "")
	log_event(_("Alternative item chosen"), "Holding", reference=doc, remarks=text)
	add_comment(doc, text)
	return doc.name


@frappe.whitelist()
def get_journey(name):
	"""Where the request is, for the Connections tab. The step-by-step record is Frappe's
	Activity and the PPE Audit Log; this is the overview."""
	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("read")
	log = frappe.qb.DocType("PPE Audit Log")

	def first(*events, like=None):
		q = (
			frappe.qb.from_(log)
			.select(log.timestamp, log.user)
			.where((log.ppe_assignment == name) | ((log.reference_doctype == doc.doctype) & (log.reference_name == name)))
			.orderby(log.timestamp)
			.limit(1)
		)
		q = q.where(log.event.like(like)) if like else q.where(log.event.isin(list(events)))
		row = q.run(as_dict=True)
		return row[0] if row else None

	def step(label, state, at=None, detail=None):
		return {
			"label": _(label),
			"state": state,  # done | current | pending | failed | skipped
			"at": at.timestamp if at else None,
			"by": frappe.utils.get_fullname(at.user) if at else None,
			"detail": detail,
		}

	issued_rows = [d for d in doc.items if flt(d.issued_qty) > 0]
	all_issued = doc.items and all(flt(d.issued_qty) >= flt(d.qty) for d in doc.items)
	steps = [step("Requested", "done", frappe._dict(timestamp=doc.creation, user=doc.owner), _(doc.assignment_type))]
	if doc.is_opening_entry:
		steps.append(
			step("Recorded as opening", "done" if doc.docstatus == 1 else "current", first("Opening entry recorded"), _("Issued before this system"))
		)
	else:
		decided = first("Assignment approved", "Assignment rejected")
		if doc.approval_status == "Rejected":
			steps.append(step("Rejected", "failed", decided, doc.approver_remarks))
		else:
			steps.append(
				step(
					"Approved",
					"done" if doc.approval_status == "Approved" else ("current" if doc.docstatus == 0 else "pending"),
					decided,
					doc.ppe_approver_name if doc.approval_status != "Approved" else None,
				)
			)
			mr_state = "pending"
			if doc.material_request:
				mr_state = "done" if frappe.db.get_value("Material Request", doc.material_request, "docstatus") == 1 else "current"
			elif doc.approval_status == "Approved":
				mr_state = "skipped"
			steps.append(step("Store request", mr_state, first("Material Request raised"), doc.material_request))
			issue_state = "done" if all_issued else ("current" if issued_rows or mr_state == "done" else "pending")
			steps.append(
				step(
					"Issued",
					issue_state,
					first("Issued"),
					_("{0} of {1} lines").format(len(issued_rows), len(doc.items)) if issued_rows and not all_issued else None,
				)
			)
	if doc.approval_status != "Rejected":
		ack = {"Acknowledged": "done", "Refused": "failed", "Not Required": "skipped"}.get(doc.acknowledgement_status)
		ack_state = ack or ("current" if issued_rows else "pending")
		steps.append(
			step(
				"Acknowledged" if doc.acknowledgement_status != "Refused" else "Refused",
				ack_state,
				first(like="Acknowledg%") if ack else None,
				_(doc.acknowledgement_method) if doc.acknowledgement_status == "Acknowledged" else doc.refusal_reason,
			)
		)
		steps.append(step("Closed", "done" if doc.status == "Closed" else "pending", None, None))

	charge = None
	if doc.get("charge_status"):
		# How many of the four steps are done at each charge status
		done = {"Pending Show-Cause": 0, "Show-Cause Issued": 1, "Response Received": 2, "Approved": 3, "Partly Recovered": 3, "Recovered": 4}
		reached = done.get(doc.charge_status, 4)  # Waived / Written Off end the track
		charge = {
			"status": doc.charge_status,
			"amount": flt(doc.approved_amount or doc.computed_amount),
			"outstanding": flt(doc.outstanding_amount),
			"steps": [
				{"label": _(label), "state": "done" if i < reached else ("current" if i == reached else "pending")}
				for i, label in enumerate(["Show-cause issued", "Employee responded", "Charge decided", "Recovered"])
			],
			"closed_as": doc.charge_status if doc.charge_status in ("Waived", "Written Off") else None,
		}

	return {"steps": steps, "charge": charge}


# Items the employee still has with them, so they can hand them back
WITH_EMPLOYEE = ("In Use", "Due for Replacement", "Expired")
RETURN_OUTCOMES = ("Return to Store", "Send for Disposal")


@frappe.whitelist()
def return_issued_ppe(name, rows, reason):
	"""The employee hands back PPE from this assignment, e.g. after refusing to acknowledge it."""
	from upande_ppe.ppe_management.stock import receive_returned_items

	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("write")
	if doc.docstatus != 1:
		frappe.throw(_("Submit the assignment first."))
	if not (reason or "").strip():
		frappe.throw(_("Record why the PPE is being returned."))
	by_name = {d.name: d for d in doc.items}
	picked = []
	for r in frappe.parse_json(rows) if isinstance(rows, str) else rows or []:
		d = by_name.get(r.get("ppe_assignment_item"))
		if not d:
			frappe.throw(_("{0} is not on {1}.").format(r.get("ppe_assignment_item"), doc.name))
		if flt(d.issued_qty) <= 0 or d.holding_status not in WITH_EMPLOYEE:
			frappe.throw(_("Row {0} ({1}) is not with the employee.").format(d.idx, d.item_name))
		if r.get("outcome") not in RETURN_OUTCOMES:
			frappe.throw(_("Row {0} ({1}): choose Return to Store or Send for Disposal.").format(d.idx, d.item_name))
		if not r.get("warehouse"):
			frappe.throw(_("Row {0} ({1}): choose the warehouse it is received into.").format(d.idx, d.item_name))
		outstanding = flt(d.issued_qty) - flt(d.returned_qty)
		qty = flt(r.get("qty"))
		if qty <= 0 or qty > outstanding:
			frappe.throw(
				_("Row {0} ({1}): return between 1 and {2}.").format(d.idx, d.item_name, frappe.format(outstanding, {"fieldtype": "Float"}))
			)
		remarks = " · ".join(filter(None, [(r.get("remarks") or "").strip(), reason.strip()]))
		picked.append(
			{
				"ppe_assignment_item": d.name,
				"outcome": r["outcome"],
				"qty": qty,
				"warehouse": r["warehouse"],
				"remarks": remarks,
				"serial_nos": r.get("serial_nos"),
			}
		)
	if not picked:
		frappe.throw(_("Pick at least one item to return."))
	receive_returned_items(doc, doc.company, picked, return_rate=get_settings().ppe_return_rate)
	doc.reload()
	doc.set_status(update=True)
	log_event(_("PPE returned by employee"), "Holding", reference=doc, qty=sum(p["qty"] for p in picked), remarks=reason)
	add_comment(
		doc,
		_("Returned: {0}. Reason: {1}").format(
			", ".join(
				f"{by_name[p['ppe_assignment_item']].item_name} × {frappe.format(p['qty'], {'fieldtype': 'Float'})} → {p['warehouse']}"
				for p in picked
			),
			reason,
		),
	)
	return doc.name


# ── form helpers ─────────────────────────────────────────────────────────────


@frappe.whitelist()
def get_replaceable_holdings(name):
	"""Old holdings this assignment replaces that have not been handed in yet."""
	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("read")
	out = []
	for d in doc.items:
		if not d.replaces:
			continue
		h = get_holding(d.replaces)
		if h.holding_status in (*ACTIVE_HOLDING_STATUSES, "Replaced"):
			out.append(
				{
					"ppe_assignment_item": h.name,
					"ppe_assignment": h.parent,
					"item_code": h.item_code,
					"item_name": h.item_name,
					"qty": flt(h.issued_qty) - flt(h.returned_qty),
					"holding_status": h.holding_status,
					"replacement_reason": d.replacement_reason,
					"mark_for_disposal": d.mark_for_disposal,
					"source_inspection": d.source_inspection,
					"new_row": d.name,
				}
			)
	return out


@frappe.whitelist()
def make_old_ppe_return(name, outcome, holdings, remarks=None):
	"""Create > Return of Old PPE. Return to Store / Send for Disposal: a draft Stock Entry for the
	chosen old items, for the store keeper to check against what was handed in and submit (the
	holdings move on submit). Not Returned: recorded straight away (no stock moves)."""
	from upande_ppe.ppe_management.stock import RETURN_ENTRY_TYPES, new_return_entry

	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("write")
	if doc.docstatus != 1:
		frappe.throw(_("Submit the assignment first."))
	holdings = frappe.parse_json(holdings) if isinstance(holdings, str) else holdings
	if not holdings:
		frappe.throw(_("Pick at least one old item."))
	allowed = {r["ppe_assignment_item"]: r for r in get_replaceable_holdings(name)}
	for h in holdings:
		if h not in allowed:
			frappe.throw(_("{0} is not an old item this assignment replaces that is still open.").format(h))

	if outcome == "Not Returned":
		for h in holdings:
			set_holding_status(h, "Lost", reference=doc, event=_("Not returned"), remarks=remarks)
		add_comment(doc, _("Old PPE not returned: {0}").format(", ".join(allowed[h]["item_name"] for h in holdings)))
		return None
	if outcome not in RETURN_ENTRY_TYPES:
		frappe.throw(_("Choose Send for Disposal, Return to Store or Not Returned."))
	return new_return_entry(
		outcome,
		[{"reference": doc, "ppe_assignment_item": h, "ppe_inspection": allowed[h]["source_inspection"]} for h in holdings],
		return_rate=get_settings().ppe_return_rate,
	)


STATUS_ACTIONS = ("Hold", "Resume", "Close", "Re-open")


@frappe.whitelist()
def update_assignment_status(name, action, reason=None):
	"""Status > Hold / Resume / Close / Re-open, as on a Purchase Order. Hold stops issuing until
	resumed; Close ends the request (what is not issued never will be, its own Material Request is
	stopped). Returns stay open either way: the employee can always hand PPE back."""
	if action not in STATUS_ACTIONS:
		frappe.throw(_("Unknown action {0}").format(action))
	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("write")
	if doc.docstatus != 1 or doc.approval_status != "Approved" or doc.is_opening_entry:
		frappe.throw(_("Only an approved assignment can be put on hold or closed."))
	reason = (reason or "").strip()
	if action in ("Hold", "Close") and not reason:
		frappe.throw(_("Give the reason."))
	pending = any(flt(d.qty) > flt(d.issued_qty) for d in doc.items)
	if action == "Hold":
		if cint(doc.manually_closed) or cint(doc.on_hold):
			frappe.throw(_("{0} is already {1}.").format(name, _(doc.status)))
		if not pending:
			frappe.throw(_("Everything has been issued; there is nothing to hold."))
		doc.db_set({"on_hold": 1, "status_reason": reason}, update_modified=False)
	elif action == "Resume":
		if not cint(doc.on_hold):
			frappe.throw(_("{0} is not on hold.").format(name))
		doc.db_set({"on_hold": 0, "status_reason": None}, update_modified=False)
	elif action == "Close":
		if cint(doc.manually_closed):
			frappe.throw(_("{0} is already closed.").format(name))
		doc.db_set({"manually_closed": 1, "on_hold": 0, "status_reason": reason}, update_modified=False)
		set_request_status(doc, "Stopped")
	else:  # Re-open
		if not cint(doc.manually_closed):
			frappe.throw(_("{0} is not closed.").format(name))
		doc.db_set({"manually_closed": 0, "status_reason": None}, update_modified=False)
		set_request_status(doc, "Submitted")
	doc.reload()
	doc.set_status(update=True)
	text = _("{0}: {1}").format(_(action), reason) if reason else _(action)
	log_event(_("Assignment {0}").format(_(action).lower()), "Approval", reference=doc, remarks=reason or None)
	add_comment(doc, text)
	return doc.status


def set_request_status(doc, status):
	"""Stop (or restart) the assignment's own store request; a consolidated one serves others and
	is left alone."""
	mr = doc.material_request
	if not mr or frappe.db.get_value("Material Request", mr, "docstatus") != 1:
		return
	others = frappe.db.exists("Material Request Item", {"parent": mr, "ppe_assignment": ["not in", [doc.name, ""]]})
	current = frappe.db.get_value("Material Request", mr, "status")
	if others or (status == "Stopped" and current in ("Stopped", "Issued", "Transferred", "Received", "Ordered")):
		return
	if status == "Submitted" and current != "Stopped":
		return
	# The document's own method: closing the assignment is the permission that matters here
	frappe.get_doc("Material Request", mr).update_status(status)


@frappe.whitelist()
def make_ppe_issue_from_assignment(name):
	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("read")
	if cint(doc.on_hold) or cint(doc.manually_closed):
		frappe.throw(_("{0} is {1}; nothing can be issued until it is resumed or re-opened.").format(name, _(doc.status)))
	if doc.is_opening_entry:
		frappe.throw(_("{0} is an opening entry: the PPE was issued before this system, so it is not issued from stock.").format(name))
	if not doc.material_request:
		frappe.throw(_("There is no Material Request on this assignment."))
	from upande_ppe.ppe_management.stock import make_ppe_issue

	se = make_ppe_issue(doc.material_request)
	# A consolidated request may serve others; keep only this employee's lines
	se.items = [d for d in se.items if d.get("ppe_assignment") == doc.name]
	sizes = {d.name: d.item_code for d in doc.items}
	for d in se.items:
		size = sizes.get(d.get("ppe_assignment_item"))
		if size and size != d.item_code:
			# Size changed after the request went to the store
			d.item_code, d.item_name = size, frappe.get_cached_value("Item", size, "item_name")
			d.material_request = d.material_request_item = None
	if not se.items:
		frappe.throw(_("Everything on this assignment has already been issued."))
	return se


@frappe.whitelist()
def get_request_followup(name):
	"""Right after approval: what the Material Request still needs (fields, or the error)."""
	frappe.has_permission("PPE Assignment", "read", doc=name, throw=True)
	key = f"ppe_request_followup:{name}"
	data = frappe.cache.get_value(key)
	frappe.cache.delete_value(key)
	return data or {}


@frappe.whitelist()
def create_material_request(name, values=None):
	"""Create > Material Request on an approved assignment with no live request. Returns the
	fields still needed (to ask the user), or the new request's name."""
	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("write")
	frappe.has_permission("Material Request", "create", throw=True)
	if not doc.can_create_request():
		frappe.throw(_("{0} already has a Material Request, or nothing is left to issue.").format(name))
	values = frappe.parse_json(values) if isinstance(values, str) else (values or {})
	# Made by hand even when PPE Settings say Do Not Create: then it starts as a draft
	action = "Create as Draft" if (get_settings().material_request_action or "") == "Do Not Create" else None
	doc.make_material_request(values=values, action=action)
	if doc.flags.request_fields:
		return {"request_fields": doc.flags.request_fields}
	doc.reload()
	return {"material_request": doc.material_request}


@frappe.whitelist()
def submit_material_requests(name):
	"""PPE Approver submits the drafted store / purchase requests (PPE Settings: Create as Draft)."""
	from upande_ppe.ppe_management.stock import submit_request

	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("read")
	if frappe.session.user != doc.ppe_approver and not frappe.has_permission("Material Request", "submit"):
		frappe.throw(_("Only the PPE Approver or the store can submit these requests."), frappe.PermissionError)
	submitted = []
	for mr in (doc.material_request, doc.purchase_material_request):
		if mr and frappe.db.get_value("Material Request", mr, "docstatus") == 0:
			submitted.append(submit_request(mr))
	if not submitted:
		frappe.throw(_("There is no draft request to submit."))
	log_event(_("Material Request submitted"), "Stock", reference=doc, remarks=", ".join(submitted))
	add_comment(doc, _("Submitted {0}").format(", ".join(submitted)))
	return submitted


@frappe.whitelist()
def get_available_qty(item_code, warehouse):
	if not item_code or not warehouse:
		return 0
	return flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty"))


# ── temporary cover ──────────────────────────────────────────────────────────


def get_cover_for_action(name):
	doc = frappe.get_doc("PPE Assignment", name)
	doc.check_permission("write")
	if doc.docstatus != 1 or doc.assignment_type != "Temporary Cover" or doc.cover_status != "On Cover":
		frappe.throw(_("{0} is not a temporary cover that is still out.").format(name))
	return doc


@frappe.whitelist()
def return_temporary_cover(name, remarks=None):
	"""The employee's own item is back: the cover goes back to the store."""
	from upande_ppe.ppe_management.stock import receive_returned_items

	doc = get_cover_for_action(name)
	rows = [d for d in doc.items if flt(d.issued_qty) > 0 and d.holding_status in ACTIVE_HOLDING_STATUSES]
	if not rows and any(flt(d.issued_qty) > 0 for d in doc.items):
		frappe.throw(_("The cover items are no longer with the employee."))
	if rows:
		receive_returned_items(
			doc,
			doc.company,
			[{"ppe_assignment_item": d.name, "outcome": "Return to Store", "remarks": remarks} for d in rows],
			return_rate=get_settings().ppe_return_rate,
		)
	else:
		# Never issued: drop the open requests rather than leave the store to fill them
		for mr_name in (doc.material_request, doc.purchase_material_request):
			cancel_material_request(mr_name, doc)
	doc.db_set("cover_status", "Returned", update_modified=False)
	doc.reload()
	doc.set_status(update=True)
	log_event(_("Temporary cover returned"), "Holding", reference=doc, remarks=remarks)
	add_comment(doc, _("Temporary cover returned to the store") + (f": {remarks}" if remarks else ""))
	return doc.name


@frappe.whitelist()
def cover_not_returned(name, remarks=None):
	"""The cover did not come back: its items are marked Lost and the cover is closed."""
	doc = get_cover_for_action(name)
	if not (remarks or "").strip():
		frappe.throw(_("Say what happened to the cover."))
	issued = [d for d in doc.items if flt(d.issued_qty) > 0 and d.holding_status in ACTIVE_HOLDING_STATUSES]
	for d in issued:
		set_holding_status(d.name, "Lost", reference=doc, event=_("Temporary cover not returned"), remarks=remarks)
	if not any(flt(d.issued_qty) > 0 for d in doc.items):
		for mr_name in (doc.material_request, doc.purchase_material_request):
			cancel_material_request(mr_name, doc)
	doc.db_set("cover_status", "Not Returned", update_modified=False)
	doc.reload()
	doc.set_status(update=True)
	log_event(_("Temporary cover not returned"), "Holding", reference=doc, remarks=remarks)
	add_comment(doc, _("Temporary cover not returned: {0}").format(remarks))
	return doc.name


@frappe.whitelist()
def keep_temporary_cover(name, remarks=None):
	"""Only when agreed: the employee keeps the cover and it becomes an ordinary Additional Issue."""
	doc = get_cover_for_action(name)
	if doc.is_visitor:
		frappe.throw(_("A visitor cannot keep a temporary cover. Return it, or record it as Not Returned."))
	doc.db_set({"assignment_type": "Additional Issue", "cover_status": "Kept by Employee"})
	if is_enabled("auto_create_inspection_schedule"):
		for d in doc.items:
			if flt(d.issued_qty) > 0 and d.holding_status in ACTIVE_HOLDING_STATUSES:
				plan_next(d.name, source=doc)
	log_event(_("Temporary cover kept as Additional Issue"), "Holding", reference=doc, remarks=remarks)
	add_comment(doc, _("Employee keeps the temporary cover; now an Additional Issue") + (f": {remarks}" if remarks else ""))
	return doc.name


def open_covers(repair, employee=None):
	filters = {
		"docstatus": 1,
		"assignment_type": "Temporary Cover",
		"cover_status": "On Cover",
		"source_doctype": "PPE Repair",
		"source_name": repair,
	}
	if employee:
		filters["employee"] = employee
	return frappe.get_all("PPE Assignment", filters=filters, fields=["name", "employee", "employee_name"])
