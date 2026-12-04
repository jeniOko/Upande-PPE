# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""PPE Kit and kit matching.

The kit whose filled-in criteria all match the employee, and that has the most
of them filled in, wins. A kit with only Company filled is the company-wide
base and is merged under the winner; the specific kit's line wins when both
list the same item.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from upande_ppe.ppe_management.utils import validate_ppe_items

KIT_CRITERIA = ("department", "designation", "branch", "employment_type", "gender")


class PPEKit(Document):
	def validate(self):
		validate_ppe_items(self.items)
		seen = set()
		for d in self.items:
			if d.item_code in seen:
				frappe.throw(_("Row {0}: {1} is listed twice.").format(d.idx, frappe.bold(d.item_code)))
			seen.add(d.item_code)
			if flt(d.qty) <= 0:
				frappe.throw(_("Row {0}: Qty must be more than zero.").format(d.idx))
		self.specificity = sum(1 for c in KIT_CRITERIA if self.get(c))
		self.validate_alternatives()
		self.validate_duplicate_criteria()

	def validate_alternatives(self):
		on_kit = {d.item_code for d in self.items}
		validate_ppe_items(self.items, fieldname="alternative_item")
		for d in self.items:
			if not d.alternative_item:
				continue
			if d.alternative_item == d.item_code:
				frappe.throw(_("Row {0}: an item cannot be its own alternative.").format(d.idx))
			if d.alternative_item in on_kit:
				frappe.throw(
					_("Row {0}: {1} is already on the kit in its own right.").format(d.idx, frappe.bold(d.alternative_item))
				)

	def validate_duplicate_criteria(self):
		"""Two enabled kits with identical criteria would make matching arbitrary."""
		if not self.enabled:
			return
		filters = {"company": self.company, "enabled": 1, "name": ["!=", self.name]}
		for c in KIT_CRITERIA:
			filters[c] = self.get(c) or ["is", "not set"]
		clash = frappe.db.get_value("PPE Kit", filters)
		if clash:
			frappe.throw(
				_("PPE Kit {0} already covers exactly the same employees. Change the criteria or disable one of them.").format(
					frappe.bold(clash)
				),
				title=_("Duplicate Kit"),
			)


def get_matching_kits(employee_doc, company):
	"""(specific kit, company-wide base kit) for an employee; either may be None."""
	kits = frappe.get_all(
		"PPE Kit",
		filters={"company": company, "enabled": 1},
		fields=["name", *KIT_CRITERIA],
	)
	base, specific = None, []
	for kit in kits:
		filled = [c for c in KIT_CRITERIA if kit.get(c)]
		if not filled:
			base = base or kit.name
			continue
		if all(kit.get(c) == employee_doc.get(c) for c in filled):
			specific.append((len(filled), kit.name))

	# Most criteria wins; ties go to the alphabetically first kit so it is predictable
	specific.sort(key=lambda k: (-k[0], k[1]))
	return (specific[0][1] if specific else None), base


def get_kit_lines(employee_doc, company, kit=None):
	"""Merged kit lines for an employee, plus the kits used. No permission check.
	`kit` overrides the matched kit (chosen on the assignment); the company-wide base still applies."""
	matched, base = get_matching_kits(employee_doc, company)
	kit = kit or matched
	if kit == base:
		kit = None
	lines = {}
	for kit_name in (base, kit):  # specific kit last, so it overrides the base
		if not kit_name:
			continue
		for d in frappe.get_cached_doc("PPE Kit", kit_name).items:
			is_template = bool(frappe.get_cached_value("Item", d.item_code, "has_variants"))
			lines[d.item_code] = {
				"item_code": d.item_code,
				# A sized item stays the template; the size variant is picked on the row
				"template_item": d.item_code if is_template else None,
				"needs_size": is_template,
				"qty": flt(d.qty),
				"entitled_qty": flt(d.qty),
				"requirement": d.requirement,
				"lifespan_years": flt(d.lifespan_years),
				"kit": kit_name,
			}
	return kit, base, list(lines.values())


@frappe.whitelist()
def get_kit_items(employee, company=None, kit=None):
	"""Lines an employee is entitled to: `{kit, base_kit, items: [...]}`."""
	frappe.has_permission("PPE Assignment", "create", throw=True)
	emp = frappe.get_doc("Employee", employee)
	kit, base, items = get_kit_lines(emp, company or emp.company, kit)
	return {"kit": kit or base, "base_kit": base if kit else None, "items": items}


def get_alternative_map(employee_doc, company, kit=None):
	"""{alternative item (template or item): kit item it stands in for} for the employee's kits."""
	matched, base = get_matching_kits(employee_doc, company)
	kit = kit or matched
	out = {}
	for kit_name in filter(None, {base, kit}):
		for d in frappe.get_cached_doc("PPE Kit", kit_name).items:
			if d.get("alternative_item"):
				out[d.alternative_item] = d.item_code
	return out


@frappe.whitelist()
def get_kit_alternatives(employee, company, kit=None, kit_item=None):
	"""Alternatives the employee's kit allows, for one kit item or all: [{kit_item, item_code, item_name, has_variants}]."""
	frappe.has_permission("PPE Assignment", "read", throw=True)
	emp = frappe.get_cached_doc("Employee", employee)
	rows = []
	for alt, item in get_alternative_map(emp, company, kit).items():
		if kit_item and item != kit_item:
			continue
		rows.append(
			{
				"kit_item": item,
				"item_code": alt,
				"item_name": frappe.get_cached_value("Item", alt, "item_name"),
				"has_variants": frappe.get_cached_value("Item", alt, "has_variants"),
			}
		)
	return rows


def get_entitlements(employee, company, kit=None):
	"""{item_or_template: entitled_qty} for over-entitlement checks."""
	_kit, _base, lines = get_kit_lines(frappe.get_cached_doc("Employee", employee), company, kit)
	return {d["item_code"]: d["qty"] for d in lines}
