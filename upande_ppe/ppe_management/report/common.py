"""Filters every PPE report shares: company, period, department, designation,
branch, item group (with its children), item (with its size variants) and employee."""

import frappe
from frappe.utils import add_months, getdate, nowdate


def prepare(filters):
	filters = frappe._dict(filters or {})
	filters.to_date = getdate(filters.get("to_date") or nowdate())
	filters.from_date = getdate(filters.get("from_date") or add_months(filters.to_date, -3))
	if filters.from_date > filters.to_date:
		frappe.throw(frappe._("From Date must be before To Date."))
	return filters


def item_groups(item_group):
	"""The group and every group nested under it."""
	if not item_group:
		return None
	lft, rgt = frappe.db.get_value("Item Group", item_group, ["lft", "rgt"]) or (0, 0)
	return frappe.get_all("Item Group", filters={"lft": [">=", lft], "rgt": ["<=", rgt]}, pluck="name") or [
		item_group
	]


def selected_items(filters):
	"""The chosen PPE item and, for a sized template, all its sizes."""
	code = filters.get("item_code")
	if not code:
		return None
	return [code, *frappe.get_all("Item", filters={"variant_of": code}, pluck="name")]


def apply(
	q,
	filters,
	assignment=None,
	company=None,
	employee=None,
	date=None,
	item=None,
	item_group=None,
	snapshot=None,
):
	"""Add the common conditions to a query builder query.

	`assignment` is the PPE Assignment table (department/designation/branch
	snapshots); `snapshot` may point at another table carrying those columns.
	`item` is an item_code column, used when the row has no item_group column.
	"""
	snapshot = snapshot if snapshot is not None else assignment
	if filters.get("company") and company is not None:
		q = q.where(company == filters.company)
	if date is not None:
		q = q.where((date >= filters.from_date) & (date <= filters.to_date))
	for field in ("department", "designation", "branch"):
		if filters.get(field) and snapshot is not None:
			q = q.where(snapshot[field] == filters[field])
	if filters.get("employee") and employee is not None:
		q = q.where(employee == filters.employee)
	groups = item_groups(filters.get("item_group"))
	if groups:
		if item_group is not None:
			q = q.where(item_group.isin(groups))
		elif item is not None:
			it = frappe.qb.DocType("Item")
			q = q.where(item.isin(frappe.qb.from_(it).select(it.name).where(it.item_group.isin(groups))))
	items = selected_items(filters)
	if items and item is not None:
		q = q.where(item.isin(items))
	return q


def link(fieldname, label, options, width=150):
	return {
		"fieldname": fieldname,
		"label": frappe._(label),
		"fieldtype": "Link",
		"options": options,
		"width": width,
	}


def col(fieldname, label, fieldtype="Data", width=120, options=None):
	c = {"fieldname": fieldname, "label": frappe._(label), "fieldtype": fieldtype, "width": width}
	if options:
		c["options"] = options
	return c


# Frappe's chart colours, in an order that keeps neighbours distinct
PALETTE = ["#2490ef", "#29cd42", "#ecad4b", "#e03636", "#7575ff", "#00a7a0", "#ff85d5", "#a46ded", "#8d99a6", "#fc4f51"]


def category_bar(labels, values, colors=None, fieldtype=None):
	"""A bar chart with one colour per bar. Frappe colours per dataset, so each category is
	its own dataset, stacked so the bars stay one per label."""
	colors = colors or PALETTE
	chart = {
		"data": {
			"labels": labels,
			"datasets": [
				{"name": label, "values": [value if i == j else 0 for j in range(len(labels))]}
				for i, (label, value) in enumerate(zip(labels, values, strict=True))
			],
		},
		"type": "bar",
		"barOptions": {"stacked": 1},
		"colors": [colors[i % len(colors)] for i in range(len(labels))],
	}
	if fieldtype:
		chart["fieldtype"] = fieldtype
	return chart
