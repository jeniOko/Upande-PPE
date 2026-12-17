# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""One size of one employee, e.g. Shoe Size 42. Kits use it to pick the right variant."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import nowdate

from upande_ppe.ppe_management.sizes import attribute_values, same_value, validate_size_value


class PPEEmployeeSize(Document):
	def validate(self):
		self.size = (self.size or "").strip()
		validate_size_value(self.attribute, self.size)
		# Store the attribute's own spelling ("xl" -> "XL"), so it matches the variants
		self.size = next((v for v in attribute_values(self.attribute) if same_value(v, self.size)), self.size)
		other = frappe.db.get_value(
			"PPE Employee Size",
			{"employee": self.employee, "attribute": self.attribute, "name": ["!=", self.name]},
		)
		if other:
			frappe.throw(
				_("{0} already has a {1}: {2}. Change that record instead.").format(
					self.employee_name or self.employee, self.attribute, frappe.get_desk_link("PPE Employee Size", other)
				),
				title=_("Size Already Recorded"),
			)
		if not self.updated_on or self.has_value_changed("size"):
			self.updated_on = nowdate()
