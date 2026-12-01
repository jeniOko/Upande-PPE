"""Inspection planning, kept on PPE Inspection itself (no separate schedule document).

Each issued item has at most one open *planned* inspection: a draft Scheduled Check
with a Due Date. Submitting it plans the next one, until the item expires or leaves
the employee. The PPE Inspection Schedule report shows the whole plan.

- Repeat = PPE Lifespan (planned on issue): checks at equal shares of the item's life
  (PPE Settings > Inspect Every (% of Lifespan), 25% = 3, 6 and 9 months of a year),
  never on the expiry date itself.
- Repeat = Template Frequency (scheduled by hand): every period of the template's Frequency.
"""

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, date_diff, flt, getdate, nowdate

from upande_ppe.ppe_management.utils import get_holding, get_settings, log_event

MAX_CHECKS = 400


def lifespan_days(issue_date, expiry_date):
	"""The item's life in days; items with no expiry use the configured horizon."""
	if issue_date and expiry_date:
		return max(date_diff(expiry_date, issue_date), 1)
	months = cint(get_settings().schedule_horizon_months) or 12
	start = getdate(issue_date or nowdate())
	return max(date_diff(add_months(start, months), start), 1)


def lifespan_dates(issue_date, expiry_date):
	"""Every planned check over the item's life: exact shares, never on expiry."""
	percent = min(max(flt(get_settings().inspection_interval_percent) or 25, 1), 100)
	life = lifespan_days(issue_date, expiry_date)
	start = getdate(issue_date or nowdate())
	dates, share = [], percent
	while share < 100 and len(dates) < MAX_CHECKS:
		dates.append(getdate(add_days(start, round(life * share / 100))))
		share += percent
	return dates


def template_step(template, date):
	t = frappe.get_cached_value("PPE Inspection Template", template, ["frequency", "custom_frequency_days"], as_dict=True)
	if not t or not t.frequency:
		return None
	if t.frequency == "Weekly":
		return getdate(add_days(date, 7))
	if t.frequency == "Monthly":
		return getdate(add_months(date, 1))
	if t.frequency == "Quarterly":
		return getdate(add_months(date, 3))
	return getdate(add_days(date, max(cint(t.custom_frequency_days), 1)))


def next_due_date(holding, after, recurrence, template=None):
	"""The next check after `after`, or None when the item's life is over."""
	after = getdate(after)
	if recurrence == "Template Frequency":
		due = template_step(template, after) if template else None
		if due and holding.expiry_date and due >= getdate(holding.expiry_date):
			return None
		return due
	return next((d for d in lifespan_dates(holding.issue_date, holding.expiry_date) if d > after), None)


def open_planned(row_name):
	return frappe.get_all(
		"PPE Inspection",
		filters={"ppe_assignment_item": row_name, "docstatus": 0, "is_planned": 1},
		pluck="name",
	)


def plan_next(row_name, after=None, recurrence="PPE Lifespan", template=None, source=None):
	"""Create the next planned inspection for a holding, unless one is already open."""
	from upande_ppe.ppe_management.doctype.ppe_inspection_template.ppe_inspection_template import (
		get_default_template,
	)
	from upande_ppe.ppe_management.utils import ACTIVE_HOLDING_STATUSES

	holding = get_holding(row_name)
	if holding.holding_status not in ACTIVE_HOLDING_STATUSES or open_planned(row_name):
		return None
	due = next_due_date(holding, after or holding.issue_date, recurrence, template)
	if not due:
		frappe.db.set_value("PPE Assignment Item", row_name, "next_inspection", None, update_modified=False)
		return None
	doc = frappe.get_doc(
		{
			"doctype": "PPE Inspection",
			"inspection_type": "Scheduled Check",
			"employee": holding.employee,
			"ppe_assignment": holding.parent,
			"ppe_assignment_item": row_name,
			"item_code": holding.item_code,
			"scheduled_date": due,
			"inspection_date": None,  # set when the check is done
			"recurrence": recurrence,
			"is_planned": 1,
			"inspection_template": template or get_default_template(holding.item_group, holding.item_code),
			"source_doctype": source.doctype if source else None,
			"source_name": source.name if source else None,
		}
	)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True  # the inspector, date and findings come when it is done
	doc.insert()
	frappe.db.set_value("PPE Assignment Item", row_name, "next_inspection", doc.name, update_modified=False)
	return doc.name


def cancel_planned(row_name, reason=None):
	"""The item has left the employee (replaced, returned, lost...): drop its open planned check."""
	for name in open_planned(row_name):
		frappe.delete_doc("PPE Inspection", name, ignore_permissions=True, force=True)
	if frappe.db.get_value("PPE Assignment Item", row_name, "next_inspection"):
		frappe.db.set_value("PPE Assignment Item", row_name, "next_inspection", None, update_modified=False)
		if reason:
			log_event(_("Planned inspection dropped"), "Holding", holding=get_holding(row_name), remarks=reason)


def shift_planned(row_name, days):
	"""A repair extended the item's life: move its open planned check by the same days."""
	for name in open_planned(row_name):
		due = frappe.db.get_value("PPE Inspection", name, "scheduled_date")
		if due:
			frappe.db.set_value("PPE Inspection", name, "scheduled_date", add_days(due, cint(days)), update_modified=False)


def overdue_filters():
	return {"docstatus": 0, "scheduled_date": ["<", nowdate()]}
