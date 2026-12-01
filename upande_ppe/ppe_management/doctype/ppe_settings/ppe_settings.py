# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, get_link_to_form

from upande_ppe.ppe_management.utils import clear_ppe_cache, log_event

# Documents whose submitted rows pin a replacement reason
REASON_USAGE = (
	("PPE Assignment Item", "replacement_reason"),
	("PPE Inspection", "replacement_reason"),
	("PPE Repair Item", "reason"),
	("Bulk PPE Assignment Item", "replacement_reason"),
)

AUDITED_SWITCHES = (
	"restrict_ppe_items_to_ppe_route",
	"acknowledgement_timing",
	"enable_biometric_acknowledgement",
	"enable_ppe_cleaning",
	"enable_ppe_repair",
	"enable_ppe_charges",
	"charge_approver_role",
	"charge_basis",
	"max_deduction_installments",
	"ppe_return_rate",
)


class PPESettings(Document):
	def validate(self):
		self.validate_reasons()
		self.validate_company_defaults()
		if cint(self.early_replacement_warning) < 0 or cint(self.early_replacement_warning) > 100:
			frappe.throw(_("Early Replacement Warning must be between 0 and 100%."))
		if self.enable_biometric_acknowledgement and "upande_ta" not in frappe.get_installed_apps():
			frappe.throw(_("Biometric acknowledgement needs the Upande TA app."), title=_("Upande TA Not Installed"))

	def on_update(self):
		clear_ppe_cache()
		self.sync_salary_component_accounts()
		self.sync_biometric_on_issue_type()
		self.log_switch_changes()
		frappe.clear_cache()  # boot carries the switches

	def validate_reasons(self):
		seen = set()
		for d in self.replacement_reasons:
			d.reason = (d.reason or "").strip()
			key = d.reason.lower()
			if key in seen:
				frappe.throw(_("Replacement Reason {0} is listed twice.").format(frappe.bold(d.reason)))
			seen.add(key)

		before = self.get_doc_before_save()
		if not before:
			return
		current = {d.name: d.reason for d in self.replacement_reasons}
		for old in before.replacement_reasons:
			if old.name in current and current[old.name] == old.reason:
				continue
			usage = reason_usage(old.reason)
			if usage:
				action = _("renamed") if old.name in current else _("removed")
				frappe.throw(
					_("Replacement Reason {0} is used on {1} and cannot be {2}. Disable it instead so reports by reason never shift.").format(
						frappe.bold(old.reason), get_link_to_form(*usage), action
					),
					title=_("Reason In Use"),
				)

	def validate_company_defaults(self):
		seen = set()
		for d in self.company_defaults:
			if d.company in seen:
				frappe.throw(_("Company {0} has more than one Company Defaults row.").format(frappe.bold(d.company)))
			seen.add(d.company)
			for field in ("issue_warehouse", "disposal_warehouse"):
				wh = d.get(field)
				if wh and frappe.get_cached_value("Warehouse", wh, "company") != d.company:
					frappe.throw(_("Row {0}: warehouse {1} belongs to another company.").format(d.idx, wh))
			if d.disposal_warehouse and d.disposal_warehouse == d.issue_warehouse:
				frappe.throw(_("Row {0}: the disposal warehouse must differ from the issue warehouse.").format(d.idx))
			for field in ("ppe_expense_account", "employee_recovery_receivable_account", "ppe_recovery_account"):
				acc = d.get(field)
				if acc and frappe.get_cached_value("Account", acc, "company") != d.company:
					frappe.throw(_("Row {0}: account {1} belongs to another company.").format(d.idx, acc))
			if d.employee_recovery_receivable_account and (
				frappe.get_cached_value("Account", d.employee_recovery_receivable_account, "account_type") != "Receivable"
			):
				frappe.throw(_("Row {0}: Employee Recovery Receivable Account must be a Receivable account.").format(d.idx))

	def sync_salary_component_accounts(self):
		"""The PPE Deduction component credits each company's PPE Recovery Account."""
		component = self.ppe_deduction_salary_component
		if not component or not frappe.db.exists("Salary Component", component):
			return
		doc = frappe.get_doc("Salary Component", component)
		changed = False
		for d in self.company_defaults:
			if not d.ppe_recovery_account:
				continue
			row = next((a for a in doc.accounts if a.company == d.company), None)
			if not row:
				doc.append("accounts", {"company": d.company, "account": d.ppe_recovery_account})
				changed = True
			elif row.account != d.ppe_recovery_account:
				row.account = d.ppe_recovery_account
				changed = True
		if changed:
			doc.flags.ignore_permissions = True
			doc.save()

	def sync_biometric_on_issue_type(self):
		# Field comes from upande_stores; check the column too, its setup may not have finished
		if (
			frappe.db.has_column("Stock Entry Type", "requires_biometric_verification")
			and frappe.db.exists("Stock Entry Type", "PPE Issue")
		):
			frappe.db.set_value(
				"Stock Entry Type",
				"PPE Issue",
				"requires_biometric_verification",
				cint(self.enable_biometric_acknowledgement),
			)

	def log_switch_changes(self):
		before = self.get_doc_before_save()
		if not before:
			return
		changes = [
			f"{self.meta.get_label(f)}: {before.get(f) or '-'} → {self.get(f) or '-'}"
			for f in AUDITED_SWITCHES
			if str(before.get(f) or "") != str(self.get(f) or "")
		]
		if changes:
			log_event(_("PPE Settings changed"), "Configuration", reference=self, remarks="\n".join(changes))


def reason_usage(reason):
	for doctype, field in REASON_USAGE:
		if frappe.get_meta(doctype).istable:
			row = frappe.db.get_value(doctype, {field: reason, "docstatus": 1}, ["parenttype", "parent"])
			if row:
				return row
		elif name := frappe.db.get_value(doctype, {field: reason, "docstatus": 1}):
			return doctype, name
	return None
