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
		if self.disposable_kit:
			for d in self.items:
				d.disposable = 1  # a disposable kit: every item is worn once, not returned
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
		"""Two enabled kits with identical criteria would make matching arbitrary. Disposable kits are
		picked by the user, never matched, so any number may share criteria."""
		if not self.enabled or self.disposable_kit:
			return
		filters = {"company": self.company, "enabled": 1, "disposable_kit": 0, "name": ["!=", self.name]}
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
		# Disposable kits are chosen on the assignment, not matched to the employee
		filters={"company": company, "enabled": 1, "disposable_kit": 0},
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
	`kit` overrides the matched kit (chosen on the assignment); the company-wide base still applies.
	A disposable kit stands alone: only its own items, all disposable."""
	from upande_ppe.ppe_management.sizes import fill_sizes

	if kit and is_disposable_kit(kit):
		lines = disposable_lines(kit)
		fill_sizes(employee_doc.name if employee_doc else None, lines)
		return kit, None, add_item_details(lines)
	if employee_doc is None:
		# A visitor: no one to match kits to, so only the kit chosen, without the company-wide base
		if not kit:
			return None, None, []
		matched, base = kit, None
	else:
		matched, base = get_matching_kits(employee_doc, company)
	kit = kit or matched
	if kit == base:
		kit = None
	lines = {}
	for kit_name in (base, kit):  # specific kit last, so it overrides the base
		if not kit_name:
			continue
		kit_doc = frappe.get_cached_doc("PPE Kit", kit_name)
		for d in kit_doc.items:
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
				"disposable": 1 if (d.get("disposable") or kit_doc.get("disposable_kit")) else 0,
				"kit": kit_name,
			}
	lines = list(lines.values())
	# Sized items become the employee's size where it is known; the rest wait for Choose Sizes
	fill_sizes(employee_doc.name if employee_doc else None, lines)
	return kit, base, add_item_details(lines)


def add_item_details(lines):
	"""Name, group and UOM of each line's item (after sizing), so a row filled before the first
	save shows them: Frappe fetches them from the Item only when the form is saved."""
	for line in lines:
		item = frappe.get_cached_value("Item", line["item_code"], ["item_name", "item_group", "stock_uom", "variant_of"], as_dict=True)
		if item:
			line.update(item_name=item.item_name, item_group=item.item_group, uom=item.stock_uom, variant_of=item.variant_of)
	return lines


@frappe.whitelist()
def get_kit_items(employee=None, company=None, kit=None):
	"""Lines an employee is entitled to: `{kit, base_kit, items: [...]}`. Without an employee (a
	visitor's cover), the lines of the kit chosen."""
	frappe.has_permission("PPE Assignment", "create", throw=True)
	emp = frappe.get_doc("Employee", employee) if employee else None
	if not emp and not kit:
		return {"kit": None, "base_kit": None, "items": []}
	kit, base, items = get_kit_lines(emp, company or (emp.company if emp else None), kit)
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


def is_disposable_kit(kit):
	return bool(kit and frappe.get_cached_value("PPE Kit", kit, "disposable_kit"))


def entitlement_kit(kit):
	"""The kit to measure entitlement against: a chosen disposable kit does not change it."""
	return None if is_disposable_kit(kit) else kit


def disposable_lines(kit, packs=1):
	doc = frappe.get_cached_doc("PPE Kit", kit)
	out = []
	for d in doc.items:
		sized = bool(frappe.get_cached_value("Item", d.item_code, "has_variants"))
		out.append(
			{
				"item_code": d.item_code,
				"template_item": d.item_code if sized else None,
				"needs_size": sized,
				"qty": flt(d.qty) * packs,
				"entitled_qty": flt(d.qty) * packs,
				"requirement": "Optional",
				"lifespan_years": flt(d.lifespan_years),
				"disposable": 1,
				"kit": kit,
			}
		)
	return out


@frappe.whitelist()
def get_disposable_kits(employee, company):
	"""Disposable kits the employee may be given: enabled, of the company, and with every
	criterion they set matching the employee (no criteria: anyone)."""
	frappe.has_permission("PPE Assignment", "read", throw=True)
	emp = frappe.get_cached_doc("Employee", employee) if employee else None
	out = []
	for k in frappe.get_all(
		"PPE Kit",
		filters={"company": company, "enabled": 1, "disposable_kit": 1},
		fields=["name", "description", *KIT_CRITERIA],
		order_by="name",
	):
		if emp and any(k.get(c) and k.get(c) != emp.get(c) for c in KIT_CRITERIA):
			continue
		out.append({"name": k.name, "description": k.description})
	return out


@frappe.whitelist()
def get_disposable_kit_lines(kit, packs=1, employee=None):
	"""The items of a disposable kit, quantities times the number of packs, in the employee's sizes."""
	from upande_ppe.ppe_management.sizes import fill_sizes

	frappe.has_permission("PPE Assignment", "read", throw=True)
	doc = frappe.get_cached_doc("PPE Kit", kit)
	if not doc.disposable_kit:
		frappe.throw(_("{0} is not a disposable kit.").format(kit))
	lines = disposable_lines(kit, max(flt(packs), 1))
	fill_sizes(employee, lines)
	return add_item_details(lines)


def get_entitlements(employee, company, kit=None):
	"""{item_or_template: entitled_qty} for over-entitlement checks."""
	_kit, _base, lines = get_kit_lines(frappe.get_cached_doc("Employee", employee), company, kit)
	return {d["item_code"]: d["qty"] for d in lines}
