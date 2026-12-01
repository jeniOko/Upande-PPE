# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""The whole inspection plan, one row per check.

- Overdue / Upcoming: planned or scheduled checks not done yet (PPE Inspection drafts with a Due Date).
- Later: the rest of each item's lifespan plan, after its next planned check.
- Done: submitted Scheduled Checks, and every item of a Standard Check.
"""

import frappe
from frappe import _
from frappe.utils import add_days, getdate, nowdate

from upande_ppe.ppe_management.inspection_plan import lifespan_dates
from upande_ppe.ppe_management.report.common import apply, category_bar, col, link, prepare

STATUSES = ("Overdue", "Upcoming", "Later", "Done")


def execute(filters=None):
	filters = prepare(filters)
	data = open_checks(filters) + later_checks(filters) + done_checks(filters) + standard_checks(filters)
	if filters.get("check_status"):
		data = [d for d in data if d.check_status == filters.check_status]
	if filters.get("inspection_type"):
		data = [d for d in data if d.inspection_type == filters.inspection_type]
	order = {s: i for i, s in enumerate(STATUSES)}
	data.sort(key=lambda d: (order[d.check_status], getdate(d.due_date or nowdate())))

	columns = [
		link("employee", "Employee", "Employee", 120),
		col("employee_name", "Employee Name", width=160),
		link("department", "Department", "Department", 130),
		link("item_code", "Item", "Item", 140),
		col("item_name", "Item Name", width=150),
		col("due_date", "Due", "Date", 100),
		col("check_status", "Status", width=100),
		col("inspection_type", "Type", width=120),
		link("ppe_inspection", "Inspection", "PPE Inspection", 150),
		col("outcome", "Outcome", width=130),
		col("inspection_date", "Inspected On", "Date", 110),
		col("inspector_name", "Inspector", width=140),
		col("wearing_ppe_at_inspection", "Wearing PPE", width=110),
	]
	chart = category_bar(
		[_(s) for s in STATUSES],
		[sum(1 for d in data if d.check_status == s) for s in STATUSES],
		colors=["#e03636", "#ecad4b", "#2490ef", "#29cd42"],  # Overdue, Upcoming, Later, Done
	)
	today = getdate(nowdate())
	summary = [
		{"label": _("Overdue"), "value": sum(1 for d in data if d.check_status == "Overdue"), "indicator": "Red"},
		{
			"label": _("Due in 30 days"),
			"value": sum(1 for d in data if d.check_status == "Upcoming" and getdate(d.due_date) <= add_days(today, 30)),
			"indicator": "Orange",
		},
		{"label": _("Done"), "value": sum(1 for d in data if d.check_status == "Done"), "indicator": "Green"},
		{"label": _("Found unfit"), "value": sum(1 for d in data if d.outcome == "Unfit – Replace"), "indicator": "Red"},
	]
	return columns, data, None, chart, summary


def base_query(filters):
	ins = frappe.qb.DocType("PPE Inspection")
	pa = frappe.qb.DocType("PPE Assignment")
	q = (
		frappe.qb.from_(ins)
		.left_join(pa)
		.on(ins.ppe_assignment == pa.name)
		.select(
			ins.employee,
			ins.employee_name,
			pa.department,
			ins.item_code,
			ins.item_name,
			ins.scheduled_date,
			ins.name.as_("ppe_inspection"),
			ins.inspection_type,
			ins.outcome,
			ins.inspection_date,
			ins.inspector_name,
			ins.wearing_ppe_at_inspection,
		)
	)
	return ins, pa, q


def open_checks(filters):
	"""Planned or scheduled, not done. Overdue ones show whatever the date range."""
	ins, pa, q = base_query(filters)
	q = q.where((ins.docstatus == 0) & ins.scheduled_date.isnotnull())
	q = apply(q, filters, assignment=pa, company=ins.company, employee=ins.employee, item=ins.item_code)
	today = getdate(nowdate())
	rows = []
	for r in q.run(as_dict=True):
		due = getdate(r.scheduled_date)
		r.due_date = due
		r.check_status = "Overdue" if due < today else "Upcoming"
		r.outcome = None
		if r.check_status == "Overdue" or getdate(filters.from_date) <= due <= getdate(filters.to_date):
			rows.append(r)
	return rows


def done_checks(filters):
	ins, pa, q = base_query(filters)
	q = q.where((ins.docstatus == 1) & (ins.inspection_type == "Scheduled Check"))
	q = apply(q, filters, assignment=pa, company=ins.company, employee=ins.employee, date=ins.inspection_date, item=ins.item_code)
	rows = q.run(as_dict=True)
	for r in rows:
		r.due_date = r.scheduled_date or r.inspection_date
		r.check_status = "Done"
	return rows


def standard_checks(filters):
	"""Each item of a Standard Check, with that item's own result."""
	ins = frappe.qb.DocType("PPE Inspection")
	h = frappe.qb.DocType("PPE Inspection Holding")
	pa = frappe.qb.DocType("PPE Assignment")
	q = (
		frappe.qb.from_(h)
		.join(ins)
		.on(h.parent == ins.name)
		.join(pa)
		.on(h.ppe_assignment == pa.name)
		.select(
			ins.employee,
			ins.employee_name,
			pa.department,
			h.item_code,
			h.item_name,
			ins.inspection_date.as_("due_date"),
			ins.name.as_("ppe_inspection"),
			ins.inspection_type,
			h.condition,
			h.action,
			ins.inspection_date,
			ins.inspector_name,
			ins.wearing_ppe_at_inspection,
		)
		.where((ins.docstatus == 1) & (ins.inspection_type == "Standard Check"))
	)
	q = apply(q, filters, assignment=pa, company=ins.company, employee=ins.employee, date=ins.inspection_date, item=h.item_code)
	rows = q.run(as_dict=True)
	for r in rows:
		r.outcome = item_outcome(r)
		r.check_status = "Done"
	return rows


def item_outcome(row):
	if row.action == "Replace":
		return "Unfit – Replace"
	if row.action in ("Clean", "Repair") or row.condition in ("Worn Out", "Damaged", "Not Presented"):
		return "Fit – Monitor"
	return "Fit for Use"


def later_checks(filters):
	"""The rest of each in-use item's lifespan plan, after its next planned check."""
	if filters.get("check_status") not in (None, "", "Later"):
		return []
	ai = frappe.qb.DocType("PPE Assignment Item")
	pa = frappe.qb.DocType("PPE Assignment")
	ins = frappe.qb.DocType("PPE Inspection")
	q = (
		frappe.qb.from_(ai)
		.join(pa)
		.on(ai.parent == pa.name)
		.left_join(ins)
		.on(ai.next_inspection == ins.name)
		.select(
			pa.employee,
			pa.employee_name,
			pa.department,
			ai.item_code,
			ai.item_name,
			ai.issue_date,
			ai.expiry_date,
			ins.scheduled_date.as_("next_due"),
			ins.recurrence,
		)
		.where((pa.docstatus == 1) & ai.holding_status.isin(["In Use", "In Cleaning", "In Repair"]) & ai.next_inspection.isnotnull())
	)
	q = apply(q, filters, assignment=pa, company=pa.company, employee=pa.employee, item=ai.item_code)
	frm, to = getdate(filters.from_date), getdate(filters.to_date)
	rows = []
	for h in q.run(as_dict=True):
		if h.recurrence != "PPE Lifespan" or not h.next_due:
			continue
		for due in lifespan_dates(h.issue_date, h.expiry_date):
			if due > getdate(h.next_due) and frm <= due <= to:
				rows.append(
					frappe._dict(
						employee=h.employee,
						employee_name=h.employee_name,
						department=h.department,
						item_code=h.item_code,
						item_name=h.item_name,
						due_date=due,
						check_status="Later",
						inspection_type="Scheduled Check",
					)
				)
	return rows
