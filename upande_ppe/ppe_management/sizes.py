"""Sizes.

PPE that comes in sizes is an ERPNext Item template whose variants are the sizes
(Item Attribute "Shoe Size": 40, 41, 42 …). Each employee's sizes are kept once,
as PPE Employee Size records (one per attribute), so a kit's sized item turns into
the right variant by itself. With no recorded size, the size last issued to the
employee is used. Sizes picked on a request are recorded when it is submitted.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, nowdate

from upande_ppe.ppe_management.utils import get_ppe_item_groups


# ── item side ────────────────────────────────────────────────────────────────


def is_template(item_code):
	return bool(item_code and cint(frappe.get_cached_value("Item", item_code, "has_variants")))


def template_of(item_code):
	"""The template a sized item belongs to: itself for a template, its parent for a variant, else None."""
	if not item_code:
		return None
	if is_template(item_code):
		return item_code
	return frappe.get_cached_value("Item", item_code, "variant_of") or None


def template_attributes(template):
	"""The attributes a template's variants differ by, e.g. ["Shoe Size"]."""
	return frappe.get_all(
		"Item Variant Attribute",
		filters={"parent": template, "parenttype": "Item"},
		pluck="attribute",
		order_by="idx",
	)


def variant_values(item_code):
	"""{attribute: value} of a variant; empty for anything else."""
	if not item_code or not frappe.get_cached_value("Item", item_code, "variant_of"):
		return {}
	return {
		d.attribute: d.attribute_value
		for d in frappe.get_all(
			"Item Variant Attribute",
			filters={"parent": item_code, "parenttype": "Item"},
			fields=["attribute", "attribute_value"],
			order_by="idx",
		)
		if d.attribute_value not in (None, "")
	}


def line_size(item_code, typed=None):
	"""A line's size: a sized item's (variant or template) comes from the item; any other item
	keeps the size typed on the line, for clients that do not use variants."""
	if not item_code:
		return None
	if frappe.get_cached_value("Item", item_code, "variant_of") or is_template(item_code):
		return size_label(item_code) or None
	return (typed or "").strip() or None


def size_label(item_code):
	"""A variant's size as people say it, e.g. "42" or "L / Long"; blank for plain items."""
	return " / ".join(str(v) for v in variant_values(item_code).values())


def get_variants(template):
	"""Enabled sizes of a template: [{item_code, item_name, values: {attribute: value}, size}]."""
	names = frappe.get_all("Item", filters={"variant_of": template, "disabled": 0}, fields=["name", "item_name"])
	if not names:
		return []
	values = {}
	for d in frappe.get_all(
		"Item Variant Attribute",
		filters={"parent": ["in", [n.name for n in names]], "parenttype": "Item"},
		fields=["parent", "attribute", "attribute_value"],
		order_by="idx",
	):
		values.setdefault(d.parent, {})[d.attribute] = d.attribute_value
	out = [
		{
			"item_code": n.name,
			"item_name": n.item_name,
			"values": values.get(n.name, {}),
			"size": " / ".join(str(v) for v in values.get(n.name, {}).values() if v not in (None, "")),
		}
		for n in names
	]
	attributes = template_attributes(template)
	order = size_order(attributes)
	out.sort(key=lambda v: (*(order(a, v["values"].get(a)) for a in attributes), v["item_code"]))
	return out


def size_order(attributes):
	"""Sort key per attribute: numeric sizes by number, others in the order set on the Item Attribute."""
	positions = {}
	for a in attributes:
		positions[a] = {v: i for i, v in enumerate(attribute_values(a))}

	def key(attribute, value):
		if value in (None, ""):
			return (2, 0, "")
		pos = positions.get(attribute, {})
		if value in pos:
			return (0, pos[value], "")
		try:
			return (1, float(value), "")
		except (TypeError, ValueError):
			return (1, 0, str(value))

	return key


def attribute_values(attribute):
	"""The sizes an attribute allows, in order: its listed values, or the numeric range."""
	attr = frappe.get_cached_doc("Item Attribute", attribute)
	if cint(attr.numeric_values):
		step = flt(attr.increment) or 1
		values, v = [], flt(attr.from_range)
		while v <= flt(attr.to_range) + 1e-9 and len(values) < 500:
			values.append(fmt_number(v))
			v += step
		return values
	return [d.attribute_value for d in attr.item_attribute_values]


def fmt_number(v):
	v = round(flt(v), 6)
	return str(int(v)) if v == int(v) else str(v)


def same_value(a, b):
	if a in (None, "") or b in (None, ""):
		return False
	if str(a).strip().lower() == str(b).strip().lower():
		return True
	try:
		return abs(float(a) - float(b)) < 1e-9
	except (TypeError, ValueError):
		return False


def find_variant(template, sizes):
	"""The size of `template` matching {attribute: value}, or None when any attribute is unknown."""
	attributes = template_attributes(template)
	if not attributes or any(sizes.get(a) in (None, "") for a in attributes):
		return None
	for v in get_variants(template):
		if all(same_value(v["values"].get(a), sizes[a]) for a in attributes):
			return v["item_code"]
	return None


# ── employee side ────────────────────────────────────────────────────────────


def employee_sizes(employee):
	"""{attribute: size} recorded for an employee."""
	if not employee:
		return {}
	return dict(
		frappe.get_all(
			"PPE Employee Size",
			filters={"employee": employee},
			fields=["attribute", "size"],
			as_list=True,
		)
	)


def last_issued_variant(employee, template):
	"""The size of `template` most recently issued to the employee, if still enabled."""
	rows = frappe.db.sql(
		"""select ai.item_code
		from `tabPPE Assignment Item` ai
		join `tabPPE Assignment` a on a.name = ai.parent
		join `tabItem` i on i.name = ai.item_code
		where a.employee = %s and a.docstatus = 1 and ai.issued_qty > 0
			and i.variant_of = %s and i.disabled = 0
		order by a.posting_date desc, a.creation desc
		limit 1""",
		(employee, template),
	)
	return rows[0][0] if rows else None


def suggest_size(employee, template, sizes=None):
	"""(variant, source) for an employee: from their recorded sizes, else the size last issued."""
	if not employee or not template:
		return None, None
	variant = find_variant(template, employee_sizes(employee) if sizes is None else sizes)
	if variant:
		return variant, "profile"
	variant = last_issued_variant(employee, template)
	if variant:
		return variant, "last_issued"
	return None, None


def fill_sizes(employee, rows):
	"""Swap template lines (dicts or child rows with `item_code` and `template_item`) for the
	employee's size. Returns how many were filled; the rest still need a size picked."""
	if not employee:
		return 0
	sizes = employee_sizes(employee)
	filled = 0
	for row in rows:
		code = row.get("item_code")
		if not is_template(code):
			continue
		variant, _source = suggest_size(employee, code, sizes)
		if not variant:
			continue
		set_row(row, "template_item", row.get("template_item") or code)
		set_row(row, "item_code", variant)
		set_row(row, "item_name", frappe.get_cached_value("Item", variant, "item_name"))
		if isinstance(row, dict) and "needs_size" in row:
			row["needs_size"] = False
		filled += 1
	return filled


def set_row(row, key, value):
	if isinstance(row, dict):
		row[key] = value
	else:
		row.set(key, value)


def remember_sizes(employee, item_codes, reference=None):
	"""Record the sizes of the variants given to an employee, so the next kit fills them in."""
	if not employee:
		return
	learned = {}
	for code in item_codes:
		learned.update(variant_values(code))
	for attribute, size in learned.items():
		set_employee_size(employee, attribute, size, reference)


def set_employee_size(employee, attribute, size, reference=None):
	"""Record one size; unchanged sizes are left alone (their date says when last confirmed by hand)."""
	name = frappe.db.get_value("PPE Employee Size", {"employee": employee, "attribute": attribute})
	doc = frappe.get_doc("PPE Employee Size", name) if name else frappe.new_doc("PPE Employee Size")
	if name and same_value(doc.size, size):
		return
	doc.update(
		{
			"employee": employee,
			"attribute": attribute,
			"size": str(size),
			"updated_on": nowdate(),
			"reference_doctype": reference.doctype if reference else None,
			"reference_name": reference.name if reference else None,
		}
	)
	doc.flags.ignore_permissions = True
	doc.save()


# ── for the forms ────────────────────────────────────────────────────────────


@frappe.whitelist()
def get_size_choices(item_codes, warehouse=None, employee=None):
	"""For each sized item (template or size): {template, template_name, suggested, source, sizes: [...]}
	with each size's stock in `warehouse`. Plain items are left out."""
	frappe.has_permission("PPE Assignment", "read", throw=True)
	item_codes = frappe.parse_json(item_codes) if isinstance(item_codes, str) else (item_codes or [])
	sizes = employee_sizes(employee)
	out = {}
	for code in set(filter(None, item_codes)):
		template = template_of(code)
		if not template:
			continue
		variants = get_variants(template)
		stock = {}
		if warehouse and variants:
			stock = dict(
				frappe.get_all(
					"Bin",
					filters={"warehouse": warehouse, "item_code": ["in", [v["item_code"] for v in variants]]},
					fields=["item_code", "actual_qty"],
					as_list=True,
				)
			)
		for v in variants:
			v["actual_qty"] = flt(stock.get(v["item_code"]))
		suggested, source = suggest_size(employee, template, sizes)
		out[code] = {
			"template": template,
			"template_name": frappe.get_cached_value("Item", template, "item_name"),
			"attributes": template_attributes(template),
			"suggested": suggested,
			"source": source,
			"sizes": variants,
		}
	return out


@frappe.whitelist()
def get_size_labels(item_codes):
	"""{item_code: size} for variants, to show the size next to the code."""
	frappe.has_permission("PPE Assignment", "read", throw=True)
	item_codes = frappe.parse_json(item_codes) if isinstance(item_codes, str) else (item_codes or [])
	return {code: size_label(code) for code in set(filter(None, item_codes)) if size_label(code)}


def ppe_size_attributes():
	"""The attributes PPE items come in sizes by (from the templates in the PPE item groups)."""
	groups = get_ppe_item_groups()
	if not groups:
		return {}
	templates = frappe.get_all("Item", filters={"has_variants": 1, "disabled": 0, "item_group": ["in", groups]}, pluck="name")
	if not templates:
		return {}
	used = {}
	for d in frappe.get_all(
		"Item Variant Attribute",
		filters={"parent": ["in", templates], "parenttype": "Item"},
		fields=["attribute", "parent"],
	):
		used.setdefault(d.attribute, []).append(frappe.get_cached_value("Item", d.parent, "item_name") or d.parent)
	return used


@frappe.whitelist()
def get_employee_size_sheet(employee):
	"""Every PPE size attribute with its allowed values and the employee's recorded size."""
	frappe.has_permission("PPE Employee Size", "read", throw=True)
	recorded = {
		d.attribute: d
		for d in frappe.get_all(
			"PPE Employee Size",
			filters={"employee": employee},
			fields=["attribute", "size", "updated_on", "reference_doctype", "reference_name"],
		)
	}
	used = ppe_size_attributes()
	out = []
	for attribute in sorted(set(used) | set(recorded)):
		r = recorded.get(attribute) or {}
		out.append(
			{
				"attribute": attribute,
				"values": attribute_values(attribute) if frappe.db.exists("Item Attribute", attribute) else [],
				"items": sorted(set(used.get(attribute, []))),
				"size": r.get("size"),
				"updated_on": r.get("updated_on"),
				"reference_doctype": r.get("reference_doctype"),
				"reference_name": r.get("reference_name"),
			}
		)
	return out


@frappe.whitelist()
def save_employee_sizes(employee, sizes):
	"""Set an employee's sizes from the PPE Sizes dialog: {attribute: size}; blank removes it."""
	frappe.has_permission("PPE Employee Size", "write", throw=True)
	sizes = frappe.parse_json(sizes) if isinstance(sizes, str) else (sizes or {})
	for attribute, size in sizes.items():
		name = frappe.db.get_value("PPE Employee Size", {"employee": employee, "attribute": attribute})
		if size in (None, ""):
			if name:
				frappe.delete_doc("PPE Employee Size", name)
			continue
		doc = frappe.get_doc("PPE Employee Size", name) if name else frappe.new_doc("PPE Employee Size")
		if name and same_value(doc.size, size):
			continue
		doc.update(
			{
				"employee": employee,
				"attribute": attribute,
				"size": str(size),
				"updated_on": nowdate(),
				"reference_doctype": None,
				"reference_name": None,
			}
		)
		doc.save()
	return employee_sizes(employee)


@frappe.whitelist()
def get_attribute_values(attribute):
	"""The sizes a Size Type allows, for people who may not read Item Attributes."""
	frappe.has_permission("PPE Employee Size", "read", throw=True)
	return attribute_values(attribute) if frappe.db.exists("Item Attribute", attribute) else []


def validate_size_value(attribute, size):
	"""A size must be one the attribute allows, so it can match a variant."""
	allowed = attribute_values(attribute)
	if allowed and not any(same_value(size, v) for v in allowed):
		frappe.throw(
			_("{0} is not a {1}. Allowed: {2}").format(frappe.bold(size), attribute, ", ".join(allowed[:40])),
			title=_("Unknown Size"),
		)
