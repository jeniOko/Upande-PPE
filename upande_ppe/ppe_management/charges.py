"""Cost recovery shared by PPE Assignment, PPE Repair and PPE Exit Clearance.

The charge has its own approval, separate from the PPE issue, and every step is
a named action with a role check, an audit-log entry and a timeline comment:

  Pending Show-Cause -> Show-Cause Issued -> Response Received -> Approved | Waived
  Approved -> (Payroll Deduction | Direct Payment | Final Dues) -> Partly Recovered -> Recovered

Payroll Deduction and Final Dues need both the printed consent stamp and the
signed copy before anything is deducted (Employment Act s.19).
"""

import frappe
from frappe import _
from frappe.utils import add_months, cint, flt, get_last_day, getdate, now_datetime, nowdate

from upande_ppe.ppe_management.utils import (
	attach_evidence,
	dimension_values,
	add_comment,
	check_charge_approver,
	get_company_defaults,
	get_cost_center,
	get_settings,
	is_enabled,
	log_event,
)

CHARGE_DOCTYPES = ("PPE Assignment", "PPE Repair", "PPE Exit Clearance")
OPEN_STATUSES = ("Pending Show-Cause", "Show-Cause Issued", "Response Received")


def refresh_charge(doc):
	"""Recompute the chargeable amount. Frozen once a decision is made."""
	enabled = is_enabled("enable_ppe_charges")
	lines = doc.get_chargeable_lines() if enabled else []
	doc.has_chargeable_lines = 1 if lines else 0
	if doc.get("charge_status") in (None, "", *OPEN_STATUSES):
		doc.computed_amount = flt(doc.get_charge_amount(), 2) if lines else 0


def open_charge(doc):
	"""Start the show-cause step once there is something to recover."""
	if doc.has_chargeable_lines and flt(doc.computed_amount) > 0 and not doc.get("charge_status"):
		doc.db_set("charge_status", "Pending Show-Cause")
		log_event(_("Charge opened"), "Charge", reference=doc, amount=doc.computed_amount)


def release_recovery(doc):
	"""Cancelling a PPE document: undo the cost recovery that has not been paid yet (Additional
	Salary not on a submitted slip, a Journal Entry with no payment, a draft Full and Final line).
	Recovery already paid or finalised in payroll stops the cancel, with what to do instead."""
	if not (doc.get("additional_salary") or doc.get("recovery_journal_entry") or doc.get("full_and_final_statement")):
		return
	cancel_unrecovered(doc, _("{0} cancelled").format(doc.name))
	left = []
	if doc.get("recovery_journal_entry"):
		left.append(_("payments were received against Journal Entry {0}: refund or cancel the payment first").format(doc.recovery_journal_entry))
	if doc.get("full_and_final_statement"):
		left.append(_("Full and Final Statement {0} is submitted: settle it in payroll").format(doc.full_and_final_statement))
	if left:
		frappe.throw("<br>".join(left), title=_("Recovery Already Made"))
	doc.db_set(
		{"additional_salary": None, "recovery_journal_entry": None, "full_and_final_statement": None},
		update_modified=False,
	)



# ── actions ──────────────────────────────────────────────────────────────────


@frappe.whitelist()
def charge_action(doctype, name, action, args=None):
	if doctype not in CHARGE_DOCTYPES:
		frappe.throw(_("Not a PPE charge document"))
	args = frappe._dict(frappe.parse_json(args) if args else {})
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("write")
	if doc.docstatus != 1:
		frappe.throw(_("Submit {0} first.").format(_(doctype)))
	if not doc.has_chargeable_lines:
		frappe.throw(_("Nothing on this document is applicable to cost recovery."))

	handler = ACTIONS.get(action)
	if not handler:
		frappe.throw(_("Unknown action {0}").format(action))
	result = handler(doc, args)
	doc.reload()
	return result or doc.as_dict()


def _save(doc, event, remarks=None, amount=None):
	doc.flags.ignore_permissions = True
	doc.save()
	log_event(event, "Charge", reference=doc, remarks=remarks, amount=amount)
	add_comment(doc, f"{event}" + (f": {remarks}" if remarks else ""))


def _require_status(doc, *statuses):
	if doc.charge_status not in statuses:
		frappe.throw(
			_("This step needs the charge to be {0}; it is {1}.").format(
				" / ".join(_(s) for s in statuses), frappe.bold(_(doc.charge_status or "not open"))
			),
			title=_("Wrong Step"),
		)


def issue_show_cause(doc, args):
	_require_status(doc, "Pending Show-Cause", "Show-Cause Issued")
	doc.show_cause_date = args.get("show_cause_date") or nowdate()
	doc.charge_status = "Show-Cause Issued"
	_save(doc, _("Show-cause letter issued"), _("Dated {0}").format(frappe.format(doc.show_cause_date, "Date")))


RESPONSES = ("Accepts the Charge", "Disputes the Charge", "No Response")


def record_response(doc, args):
	_require_status(doc, "Show-Cause Issued", "Response Received")
	response = args.get("employee_response")
	if response not in RESPONSES:
		frappe.throw(_("Choose the employee's response: {0}.").format(", ".join(_(r) for r in RESPONSES)))
	evidence = args.get("response_evidence")
	if response != "No Response" and not evidence:
		frappe.throw(
			_("Attach the employee's signed response; it is the proof of what they agreed to or disputed."),
			title=_("Signed Response Required"),
		)
	doc.employee_response = response
	doc.response_date = args.get("response_date") or nowdate()
	doc.response_evidence = evidence
	doc.response_remarks = (args.get("response_remarks") or "").strip() or None
	doc.charge_status = "Response Received"
	_save(doc, _("Employee response recorded"), " · ".join(filter(None, [_(response), doc.response_remarks])))
	attach_evidence(doc, evidence, "response_evidence")


def approve(doc, args):
	check_charge_approver()
	_require_status(doc, "Response Received")
	settings = get_settings()
	amount = flt(args.get("approved_amount"), 2)
	method = args.get("recovery_method")
	if amount <= 0:
		frappe.throw(_("Approved Amount must be more than zero. Use Waive to recover nothing."))
	if amount > flt(doc.computed_amount, 2):
		frappe.throw(
			_("Approved Amount cannot exceed the computed amount of {0}.").format(
				frappe.format(doc.computed_amount, {"fieldtype": "Currency"})
			)
		)
	if method not in doc.meta.get_field("recovery_method").options.split("\n") or not method:
		frappe.throw(_("Choose a Recovery Method."))

	doc.approved_amount = amount
	doc.recovery_method = method
	doc.decision_remarks = args.get("decision_remarks")
	doc.approved_by = frappe.session.user
	doc.approved_on = now_datetime()
	doc.charge_status = "Approved"
	doc.outstanding_amount = amount

	if method == "Payroll Deduction":
		installments = cint(args.get("installments")) or 1
		max_installments = cint(settings.max_deduction_installments) or 1
		if installments < 1 or installments > max_installments:
			frappe.throw(_("Installments must be between 1 and {0}.").format(max_installments))
		if not args.get("first_payroll_date"):
			frappe.throw(_("Set the First Payroll Date."))
		if not settings.ppe_deduction_salary_component:
			frappe.throw(_("Set the PPE Deduction Salary Component in PPE Settings > Cost Recovery."))
		doc.installments = installments
		doc.first_payroll_date = args.first_payroll_date

	_save(
		doc,
		_("Charge approved"),
		_("{0} by {1}").format(frappe.format(amount, {"fieldtype": "Currency"}), _(method))
		+ (f". {doc.decision_remarks}" if doc.decision_remarks else ""),
		amount=amount,
	)

	if method == "Direct Payment":
		make_recovery_journal_entry(doc)


def waive(doc, args):
	check_charge_approver()
	_require_status(doc, *OPEN_STATUSES)
	if not (args.get("decision_remarks") or "").strip():
		frappe.throw(_("Give the reason for waiving the charge."))
	doc.charge_status = "Waived"
	doc.approved_amount = 0
	doc.outstanding_amount = 0
	doc.decision_remarks = args.decision_remarks.strip()
	doc.approved_by = frappe.session.user
	doc.approved_on = now_datetime()
	_save(doc, _("Charge waived"), doc.decision_remarks)


def stamp_consent(doc, args):
	"""Called by the Print Consent Form button just before printing."""
	_require_status(doc, "Approved")
	if doc.recovery_method not in ("Payroll Deduction", "Final Dues"):
		frappe.throw(_("A consent form is only needed for payroll or final-dues recovery."))
	doc.consent_form_generated_on = now_datetime()
	_save(doc, _("Consent form printed"))


def _require_signed_consent(doc):
	if not doc.consent_form_generated_on:
		frappe.throw(_("Print the consent form first."), title=_("Consent Required"))
	if not doc.signed_consent_form:
		frappe.throw(
			_("Attach the employee's signed consent form. Printing alone does not show the employee agreed."),
			title=_("Signed Consent Required"),
		)


def attach_signed_consent(doc, args):
	_require_status(doc, "Approved")
	if not args.get("signed_consent_form"):
		frappe.throw(_("Attach the signed consent form."))
	if not doc.consent_form_generated_on:
		frappe.throw(_("Print the consent form first, so the signed copy matches it."))
	doc.signed_consent_form = args.signed_consent_form
	_save(doc, _("Signed consent form attached"))
	attach_evidence(doc, doc.signed_consent_form, "signed_consent_form")


def create_additional_salary(doc, args):
	_require_status(doc, "Approved")
	if doc.recovery_method != "Payroll Deduction":
		frappe.throw(_("Recovery Method is not Payroll Deduction."))
	if doc.additional_salary:
		frappe.throw(_("Additional Salary {0} already exists.").format(doc.additional_salary))
	_require_signed_consent(doc)

	settings = get_settings()
	installments = cint(doc.installments) or 1
	first = getdate(doc.first_payroll_date)
	addl = frappe.new_doc("Additional Salary")
	addl.employee = doc.employee
	addl.company = doc.company
	addl.salary_component = settings.ppe_deduction_salary_component
	addl.amount = flt(flt(doc.approved_amount) / installments, 2)
	addl.overwrite_salary_structure_amount = 0
	addl.ref_doctype = doc.doctype
	addl.ref_docname = doc.name
	if installments > 1:
		addl.is_recurring = 1
		addl.from_date = first
		addl.to_date = get_last_day(add_months(first, installments - 1))
	else:
		addl.payroll_date = first
	addl.flags.ignore_permissions = True
	addl.insert()
	addl.submit()

	doc.additional_salary = addl.name
	_save(
		doc,
		_("Additional Salary created"),
		_("{0} x {1} from {2}").format(
			installments, frappe.format(addl.amount, {"fieldtype": "Currency"}), frappe.format(first, "Date")
		),
		amount=doc.approved_amount,
	)


def make_recovery_journal_entry(doc):
	defaults = get_company_defaults(
		doc.company, ["employee_recovery_receivable_account", "ppe_recovery_account"]
	)
	je = frappe.new_doc("Journal Entry")
	je.voucher_type = "Journal Entry"
	je.company = doc.company
	je.posting_date = nowdate()
	je.user_remark = _("PPE cost recovery from {0} for {1} {2}").format(doc.employee_name, _(doc.doctype), doc.name)
	cost_center = get_cost_center(doc.company, doc.employee)
	dimensions = dimension_values(doc)
	je.append(
		"accounts",
		{
			**dimensions,
			"account": defaults.employee_recovery_receivable_account,
			"party_type": "Employee",
			"party": doc.employee,
			"debit_in_account_currency": doc.approved_amount,
			"cost_center": cost_center,
		},
	)
	je.append(
		"accounts",
		{
			**dimensions,
			"account": defaults.ppe_recovery_account,
			"credit_in_account_currency": doc.approved_amount,
			"cost_center": cost_center,
		},
	)
	je.flags.ignore_permissions = True
	je.insert()
	je.submit()
	doc.db_set("recovery_journal_entry", je.name)
	log_event(_("Recovery Journal Entry posted"), "Charge", reference=doc, amount=doc.approved_amount, remarks=je.name)


def make_payment_entry(doc, args):
	"""Unsaved Payment Entry (Receive) against the recovery Journal Entry."""
	_require_status(doc, "Approved", "Partly Recovered")
	if not doc.recovery_journal_entry:
		frappe.throw(_("There is no recovery Journal Entry to receive against."))
	frappe.has_permission("Payment Entry", "create", throw=True)
	from erpnext.accounts.doctype.journal_entry.journal_entry import get_default_bank_cash_account

	defaults = get_company_defaults(doc.company, ["employee_recovery_receivable_account"])
	bank = get_default_bank_cash_account(doc.company, "Cash") or get_default_bank_cash_account(doc.company, "Bank") or {}
	amount = flt(doc.outstanding_amount)
	pe = frappe.new_doc("Payment Entry")
	pe.payment_type = "Receive"
	pe.company = doc.company
	pe.posting_date = nowdate()
	pe.party_type = "Employee"
	pe.party = doc.employee
	pe.party_name = doc.employee_name
	pe.update(dimension_values(doc))
	pe.paid_from = defaults.employee_recovery_receivable_account
	pe.paid_to = bank.get("account")
	pe.paid_amount = amount
	pe.received_amount = amount
	pe.reference_no = doc.name
	pe.reference_date = nowdate()
	pe.remarks = _("PPE cost recovery for {0} {1}").format(_(doc.doctype), doc.name)
	pe.append(
		"references",
		{
			"reference_doctype": "Journal Entry",
			"reference_name": doc.recovery_journal_entry,
			"total_amount": doc.approved_amount,
			"outstanding_amount": amount,
			"allocated_amount": amount,
		},
	)
	pe.setup_party_account_field()
	pe.set_missing_values()
	out = pe.as_dict()
	out.update({"__islocal": 1, "__unsaved": 1})
	return out


def add_to_final_dues(doc, args):
	_require_status(doc, "Approved")
	if doc.recovery_method != "Final Dues":
		frappe.throw(_("Recovery Method is not Final Dues."))
	_require_signed_consent(doc)
	fnf = frappe.db.get_value("Full and Final Statement", {"employee": doc.employee, "docstatus": 0}, "name")
	if not fnf:
		frappe.msgprint(
			_("No draft Full and Final Statement yet. The amount will be added automatically when HR creates it."),
			indicator="blue",
		)
		return
	statement = frappe.get_doc("Full and Final Statement", fnf)
	append_receivable(statement, doc)
	statement.flags.ignore_permissions = True
	statement.save()


def append_receivable(statement, doc):
	if any(r.reference_document == doc.name for r in statement.receivables):
		return
	defaults = get_company_defaults(doc.company, ["ppe_recovery_account"])
	statement.append(
		"receivables",
		{
			"component": "PPE Recovery",
			"reference_document_type": doc.doctype,
			"reference_document": doc.name,
			"account": defaults.ppe_recovery_account,
			"amount": doc.approved_amount,
			"status": "Unsettled",
			"remark": _("PPE not returned, per {0}").format(doc.name),
		},
	)
	if statement.name and statement.name != doc.get("full_and_final_statement"):
		doc.db_set("full_and_final_statement", statement.name)
		log_event(_("Added to Full and Final Statement"), "Charge", reference=doc, amount=doc.approved_amount, remarks=statement.name)


ACTIONS = {
	"issue_show_cause": issue_show_cause,
	"record_response": record_response,
	"approve": approve,
	"waive": waive,
	"stamp_consent": stamp_consent,
	"attach_signed_consent": attach_signed_consent,
	"create_additional_salary": create_additional_salary,
	"make_payment_entry": make_payment_entry,
	"add_to_final_dues": add_to_final_dues,
}


# ── recovery tracking ────────────────────────────────────────────────────────


def find_charge_docs(field, values):
	out = []
	for dt in CHARGE_DOCTYPES:
		if not frappe.get_meta(dt).has_field(field):
			continue
		for name in frappe.get_all(dt, filters={field: ["in", list(values)], "docstatus": 1}, pluck="name"):
			out.append(frappe.get_doc(dt, name))
	return out


def update_recovery(doc):
	recovered = 0.0
	if doc.recovery_method == "Payroll Deduction" and doc.additional_salary:
		sd = frappe.qb.DocType("Salary Detail")
		ss = frappe.qb.DocType("Salary Slip")
		res = (
			frappe.qb.from_(sd)
			.join(ss)
			.on(sd.parent == ss.name)
			.select(frappe.query_builder.functions.Sum(sd.amount))
			.where((sd.additional_salary == doc.additional_salary) & (ss.docstatus == 1) & (sd.parentfield == "deductions"))
		).run()
		recovered = flt(res[0][0]) if res else 0
	elif doc.recovery_method == "Direct Payment" and doc.recovery_journal_entry:
		per = frappe.qb.DocType("Payment Entry Reference")
		pe = frappe.qb.DocType("Payment Entry")
		rows = (
			frappe.qb.from_(per)
			.join(pe)
			.on(per.parent == pe.name)
			.select(pe.name, pe.posting_date, per.allocated_amount)
			.where((per.reference_doctype == "Journal Entry") & (per.reference_name == doc.recovery_journal_entry) & (pe.docstatus == 1))
			.orderby(pe.posting_date)
		).run(as_dict=True)
		doc.set("payment_entries", [])
		for r in rows:
			doc.append("payment_entries", {"payment_entry": r.name, "posting_date": r.posting_date, "amount": r.allocated_amount})
			recovered += flt(r.allocated_amount)
	elif doc.recovery_method == "Final Dues" and doc.get("full_and_final_statement"):
		if frappe.db.get_value("Full and Final Statement", doc.full_and_final_statement, "docstatus") == 1:
			recovered = flt(doc.approved_amount)

	previous = doc.charge_status
	doc.recovered_amount = flt(recovered, 2)
	doc.outstanding_amount = max(0, flt(doc.approved_amount) - doc.recovered_amount)
	if doc.charge_status in ("Approved", "Partly Recovered", "Recovered"):
		if doc.outstanding_amount <= 0.01 and doc.recovered_amount > 0:
			doc.charge_status = "Recovered"
		elif doc.recovered_amount > 0:
			doc.charge_status = "Partly Recovered"
		else:
			doc.charge_status = "Approved"
	doc.flags.ignore_permissions = True
	doc.save()
	if previous != doc.charge_status:
		log_event(_("Charge {0}").format(doc.charge_status), "Charge", reference=doc, amount=doc.recovered_amount)


def cancel_unrecovered(doc, reason):
	"""Undo recovery that has not happened yet (used by write-off)."""
	notes = []
	if doc.get("additional_salary"):
		used = frappe.db.exists(
			"Salary Detail",
			{"additional_salary": doc.additional_salary, "docstatus": 1, "parenttype": "Salary Slip"},
		)
		if used:
			frappe.throw(
				_("Additional Salary {0} is already on a submitted salary slip. Refund through payroll instead.").format(
					doc.additional_salary
				)
			)
		addl = frappe.get_doc("Additional Salary", doc.additional_salary)
		# Unlink first, so this document's link does not stop the Additional Salary's cancel
		frappe.db.set_value(doc.doctype, doc.name, "additional_salary", None, update_modified=False)
		if addl.docstatus == 1:
			addl.flags.ignore_permissions = True
			addl.cancel()
		notes.append(_("Additional Salary {0} cancelled").format(addl.name))
		doc.additional_salary = None
	if doc.get("full_and_final_statement"):
		fnf = frappe.get_doc("Full and Final Statement", doc.full_and_final_statement)
		if fnf.docstatus == 0:
			fnf.set("receivables", [r for r in fnf.receivables if r.reference_document != doc.name])
			fnf.flags.ignore_permissions = True
			fnf.save()
			notes.append(_("Line removed from Full and Final Statement {0}").format(fnf.name))
			doc.full_and_final_statement = None
	if doc.get("recovery_journal_entry") and not doc.get("payment_entries"):
		je = frappe.get_doc("Journal Entry", doc.recovery_journal_entry)
		frappe.db.set_value(doc.doctype, doc.name, "recovery_journal_entry", None, update_modified=False)
		if je.docstatus == 1:
			je.flags.ignore_permissions = True
			je.cancel()
		notes.append(_("Journal Entry {0} cancelled").format(je.name))
		doc.recovery_journal_entry = None
	if notes:
		log_event(_("Unrecovered amount cancelled"), "Charge", reference=doc, remarks="; ".join(notes) + f". {reason}")
	return notes


# ── doc_events ───────────────────────────────────────────────────────────────


def payment_entry_changed(doc, method=None):
	jes = {r.reference_name for r in doc.references if r.reference_doctype == "Journal Entry"}
	if jes:
		for charge_doc in find_charge_docs("recovery_journal_entry", jes):
			update_recovery(charge_doc)


def salary_slip_changed(doc, method=None):
	addl = {d.additional_salary for d in doc.get("deductions", []) if d.get("additional_salary")}
	if addl:
		for charge_doc in find_charge_docs("additional_salary", addl):
			update_recovery(charge_doc)


def full_and_final_before_insert(doc, method=None):
	"""Add approved Final Dues recoveries to a new statement."""
	for name in frappe.get_all(
		"PPE Exit Clearance",
		filters={
			"employee": doc.employee,
			"docstatus": 1,
			"recovery_method": "Final Dues",
			"charge_status": "Approved",
			"signed_consent_form": ["is", "set"],
		},
		pluck="name",
	):
		append_receivable(doc, frappe.get_doc("PPE Exit Clearance", name))


def full_and_final_after_insert(doc, method=None):
	for r in doc.receivables:
		if r.reference_document_type == "PPE Exit Clearance":
			frappe.db.set_value("PPE Exit Clearance", r.reference_document, "full_and_final_statement", doc.name)


def full_and_final_changed(doc, method=None):
	for charge_doc in find_charge_docs("full_and_final_statement", {doc.name}):
		update_recovery(charge_doc)
	if method == "on_cancel":
		for r in doc.receivables:
			if r.reference_document_type in CHARGE_DOCTYPES:
				frappe.db.set_value(r.reference_document_type, r.reference_document, "full_and_final_statement", None)


def additional_salary_on_cancel(doc, method=None):
	if doc.ref_doctype in CHARGE_DOCTYPES and doc.ref_docname and not frappe.flags.in_ppe_write_off:
		linked = frappe.db.get_value(doc.ref_doctype, doc.ref_docname, "additional_salary")
		if linked == doc.name:
			frappe.db.set_value(doc.ref_doctype, doc.ref_docname, "additional_salary", None)
			log_event(
				_("Additional Salary cancelled"),
				"Charge",
				reference=frappe.get_doc(doc.ref_doctype, doc.ref_docname),
				remarks=doc.name,
			)
