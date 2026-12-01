# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class PPEAuditLog(Document):
	"""Append-only. Rows are written by the app; nobody edits or deletes them."""

	def validate(self):
		if not self.is_new():
			frappe.throw(_("PPE Audit Log entries cannot be changed."), frappe.PermissionError)

	def on_trash(self):
		if not frappe.flags.in_uninstall:
			frappe.throw(_("PPE Audit Log entries cannot be deleted."), frappe.PermissionError)


def has_permission(doc, ptype, user=None):
	if ptype in ("write", "delete", "cancel", "submit", "amend", "create"):
		return False
	return None
