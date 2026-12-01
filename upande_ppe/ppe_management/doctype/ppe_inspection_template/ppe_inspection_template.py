# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint


class PPEInspectionTemplate(Document):
	def validate(self):
		if not self.checkpoints:
			frappe.throw(_("Add at least one checkpoint."))
		if self.frequency == "Custom" and cint(self.custom_frequency_days) <= 0:
			frappe.throw(_("Custom Frequency (Days) must be more than zero."))
		for d in self.checkpoints:
			d.checkpoint = (d.checkpoint or "").strip()
		if self.item_code:
			# The item's own group, so the template also lists under it
			self.item_group = frappe.get_cached_value("Item", self.item_code, "item_group")

	def on_update(self):
		if self.is_default and not self.disabled:
			for other in frappe.get_all(
				"PPE Inspection Template",
				filters={
					"item_group": self.item_group,
					"item_code": self.item_code or ["is", "not set"],
					"is_default": 1,
					"name": ["!=", self.name],
				},
				pluck="name",
			):
				frappe.db.set_value("PPE Inspection Template", other, "is_default", 0)


def get_default_template(item_group, item_code=None):
	"""The item's own template (the size's template item counts), else the default for the item
	group, else for its nearest ancestor."""
	if item_code:
		for code in filter(None, (item_code, frappe.get_cached_value("Item", item_code, "variant_of"))):
			own = frappe.get_all(
				"PPE Inspection Template",
				filters={"item_code": code, "disabled": 0},
				order_by="is_default desc, modified desc",
				pluck="name",
				limit=1,
			)
			if own:
				return own[0]
	if not item_group:
		return None
	lft, rgt = frappe.db.get_value("Item Group", item_group, ["lft", "rgt"]) or (None, None)
	if lft is None:
		return None
	ancestors = frappe.get_all(
		"Item Group",
		filters={"lft": ["<=", lft], "rgt": [">=", rgt]},
		order_by="lft desc",
		pluck="name",
	)
	for group in ancestors:
		name = frappe.db.get_value(
			"PPE Inspection Template",
			{"item_group": group, "item_code": ["is", "not set"], "is_default": 1, "disabled": 0},
			"name",
		)
		if name:
			return name
	return None
