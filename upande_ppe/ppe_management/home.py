"""Data for the PPE workspace home block. Every figure respects read permission."""

import frappe
from frappe import _
from frappe.utils import add_days, cint, get_fullname, getdate, nowdate

from upande_ppe.ppe_management.utils import get_settings

OPEN_CHARGE_STATUSES = ("Pending Show-Cause", "Show-Cause Issued", "Response Received", "Approved", "Partly Recovered")


def can(doctype):
	return frappe.has_permission(doctype, "read")


def count_holdings(statuses):
	ai = frappe.qb.DocType("PPE Assignment Item")
	pa = frappe.qb.DocType("PPE Assignment")
	return (
		frappe.qb.from_(ai)
		.join(pa)
		.on(ai.parent == pa.name)
		.select(frappe.query_builder.functions.Count("*"))
		.where((pa.docstatus == 1) & ai.holding_status.isin(list(statuses)))
	).run()[0][0]


def count_overdue_inspections():
	return frappe.db.count("PPE Inspection", {"docstatus": 0, "scheduled_date": ["<", nowdate()]})


def count_awaiting_disposal():
	return frappe.db.sql(
		"""select count(*) from `tabStock Entry Detail` d
		join `tabStock Entry` se on se.name = d.parent
		where se.docstatus = 1 and se.stock_entry_type = 'PPE Disposal Collection'
		and not exists (
			select 1 from `tabPPE Disposal Item` x
			where x.collection_detail = d.name and x.docstatus = 1)"""
	)[0][0]


@frappe.whitelist()
def get_home_data():
	settings = get_settings()
	today = nowdate()
	data = {
		"user": get_fullname(frappe.session.user).split(" ")[0],
		"kpis": [],
		"lifecycle": [],
		"attention": [],
		"activity": [],
		"setup": [],
		"actions": [],
	}

	def kpi(key, label, value, tone, hint, route):
		data["kpis"].append({"key": key, "label": label, "value": cint(value), "tone": tone, "hint": hint, "route": route})

	assignment = can("PPE Assignment")
	if assignment:
		kpi(
			"in_use",
			_("PPE In Use"),
			count_holdings(("In Use",)),
			"green",
			_("Items employees hold now"),
			{"report": "Employee PPE Holdings", "filters": {"status": ["In Use"]}},
		)
		kpi(
			"approvals",
			_("Awaiting Approval"),
			frappe.db.count("PPE Assignment", {"docstatus": 0, "status": "Pending Approval"}),
			"orange",
			_("Requests for Safety / HR"),
			{"list": "PPE Assignment", "filters": {"status": "Pending Approval"}},
		)
		kpi(
			"to_issue",
			_("Ready to Issue"),
			frappe.db.count("PPE Assignment", {"docstatus": 1, "status": ["in", ["Approved", "Partly Issued"]]}),
			"blue",
			_("Approved, not yet collected"),
			{"list": "PPE Assignment", "filters": {"docstatus": 1, "status": ["in", ["Approved", "Partly Issued"]]}},
		)
		kpi(
			"acknowledgement",
			_("Unacknowledged"),
			frappe.db.count("PPE Assignment", {"docstatus": 1, "acknowledgement_status": "Pending"}),
			"yellow",
			_("Issued without a signature"),
			{"list": "PPE Assignment", "filters": {"docstatus": 1, "acknowledgement_status": "Pending"}},
		)
		kpi(
			"replace",
			_("Due or Expired"),
			count_holdings(("Due for Replacement", "Expired")),
			"red",
			_("Holdings to replace"),
			{"report": "Employee PPE Holdings", "filters": {"status": ["Due for Replacement", "Expired"]}},
		)
	if can("PPE Inspection"):
		kpi(
			"inspections",
			_("Overdue Inspections"),
			count_overdue_inspections(),
			"red",
			_("Checks past their date"),
			{"list": "PPE Inspection", "filters": {"docstatus": 0, "scheduled_date": ["<", today]}},
		)
	if cint(settings.enable_ppe_cleaning) and can("PPE Cleaning"):
		kpi(
			"cleaning",
			_("Out for Cleaning"),
			count_holdings(("In Cleaning",)),
			"cyan",
			_("With the cleaner"),
			{"list": "PPE Cleaning", "filters": {"docstatus": 1, "status": ["not in", ["Returned to Employees", "Cancelled"]]}},
		)
	if cint(settings.enable_ppe_repair) and can("PPE Repair"):
		kpi(
			"repair",
			_("Out for Repair"),
			count_holdings(("In Repair",)),
			"purple",
			_("With the repairer"),
			{"list": "PPE Repair", "filters": {"docstatus": 1, "status": ["not in", ["Returned to Employee", "Cancelled"]]}},
		)
	if can("PPE Exit Clearance"):
		kpi(
			"exits",
			_("Open Exit Clearances"),
			frappe.db.count("PPE Exit Clearance", {"status": ["in", ["Draft", "Pending Return", "Partly Returned", "Pending Recovery"]]}),
			"gray",
			_("Leavers still holding PPE"),
			{"list": "PPE Exit Clearance", "filters": {"status": ["in", ["Draft", "Pending Return", "Partly Returned", "Pending Recovery"]]}},
		)
	if cint(settings.enable_ppe_charges) and assignment:
		kpi(
			"charges",
			_("Open Charges"),
			sum(
				frappe.db.count(dt, {"docstatus": 1, "charge_status": ["in", list(OPEN_CHARGE_STATUSES)]})
				for dt in ("PPE Assignment", "PPE Repair", "PPE Exit Clearance")
				if can(dt)
			),
			"orange",
			_("Show-cause to recovery"),
			{"list": "PPE Assignment", "filters": {"charge_status": ["in", list(OPEN_CHARGE_STATUSES)]}},
		)

	# The six steps of the FDD, each with what is waiting at that step
	if assignment:
		stages = [
			("kit", _("Define Kits"), frappe.db.count("PPE Kit", {"enabled": 1}) if can("PPE Kit") else None, _("enabled"), {"list": "PPE Kit"}),
			("issue", _("Request & Issue"), frappe.db.count("PPE Assignment", {"docstatus": 1, "status": ["in", ["Approved", "Partly Issued"]]}), _("to issue"), {"list": "PPE Assignment", "filters": {"docstatus": 1, "status": ["in", ["Approved", "Partly Issued"]]}}),
			("ack", _("Acknowledge"), frappe.db.count("PPE Assignment", {"docstatus": 1, "acknowledgement_status": "Pending"}), _("pending"), {"list": "PPE Assignment", "filters": {"docstatus": 1, "acknowledgement_status": "Pending"}}),
			("inspect", _("Inspect"), count_overdue_inspections() if can("PPE Inspection") else None, _("overdue"), {"report": "PPE Inspection Schedule", "filters": {"check_status": "Overdue"}}),
			("replace", _("Replace"), count_holdings(("Due for Replacement", "Expired")), _("due"), {"report": "Employee PPE Holdings", "filters": {"status": ["Due for Replacement", "Expired"]}}),
			("dispose", _("Dispose"), count_awaiting_disposal() if can("PPE Disposal") else None, _("awaiting"), {"list": "PPE Disposal"}),
		]
		data["lifecycle"] = [
			{"key": k, "label": label, "value": v, "unit": unit, "route": route}
			for k, label, v, unit, route in stages
			if v is not None
		]

	data["attention"] = get_attention(today)
	data["week"] = get_week(today) if can("PPE Inspection") else None
	data["can_view_activity"] = can("PPE Audit Log")
	if data["can_view_activity"]:
		data["activity"] = frappe.get_all(
			"PPE Audit Log",
			fields=["name", "timestamp", "user", "event", "employee_name", "item_code", "to_status", "reference_doctype", "reference_name"],
			order_by="name desc",
			limit=8,
		)
		for a in data["activity"]:
			a.user_name = get_fullname(a.user)

	data["actions"] = [
		a
		for a in (
			{"label": _("New Assignment"), "doctype": "PPE Assignment", "primary": 1},
			{"label": _("Bulk Assignment"), "doctype": "Bulk PPE Assignment"},
			{"label": _("Record Inspection"), "doctype": "PPE Inspection"},
		)
		if frappe.has_permission(a["doctype"], "create")
	]
	data["setup"] = get_setup_steps(settings)
	return data


def get_week(today):
	"""Scheduled inspections per day, Monday to Sunday: counts only, so it works at any size."""
	start = getdate(add_days(today, -getdate(today).weekday()))
	end = getdate(add_days(start, 6))
	rows = frappe.db.sql(
		# By due date, as the day's list filters (a check without a due date was not scheduled)
		"""select scheduled_date as day, sum(docstatus = 1) as done, sum(docstatus = 0) as open
		from `tabPPE Inspection`
		where inspection_type = 'Scheduled Check' and docstatus < 2 and scheduled_date between %s and %s
		group by scheduled_date""",
		(start, end),
		as_dict=True,
	)
	by_day = {getdate(r.day): r for r in rows}
	days, totals = [], {"due": 0, "done": 0, "overdue": 0}
	for i in range(7):
		day = getdate(add_days(start, i))
		r = by_day.get(day) or frappe._dict(done=0, open=0)
		done, still_open = cint(r.done), cint(r.open)
		overdue = still_open if day < getdate(today) else 0
		due = still_open - overdue
		totals["done"] += done
		totals["due"] += due
		totals["overdue"] += overdue
		days.append({"date": str(day), "done": done, "due": due, "overdue": overdue})
	return {
		"start": str(start),
		"end": str(end),
		"days": days,
		**totals,
		"overdue_before": frappe.db.count("PPE Inspection", {"docstatus": 0, "scheduled_date": ["<", start]}),
	}


def get_attention(today):
	"""What needs doing, grouped: one line per kind of work with its count (no individual rows,
	which mean little across thousands of employees). Each opens the filtered list or report."""
	items = []

	def add(tone, title, count, route):
		if count:
			items.append({"tone": tone, "title": title, "count": cint(count), "route": route})

	if can("PPE Assignment"):
		pending = {"docstatus": 0, "status": "Pending Approval"}
		mine = frappe.db.count("PPE Assignment", {**pending, "ppe_approver": frappe.session.user})
		add(
			"orange",
			_("Requests waiting for your approval"),
			mine,
			{"list": "PPE Assignment", "filters": {**pending, "ppe_approver": frappe.session.user}},
		)
		others = frappe.db.count("PPE Assignment", pending) - mine
		add(
			"gray",
			_("Requests waiting for other approvers"),
			others,
			{"list": "PPE Assignment", "filters": {**pending, "ppe_approver": ["!=", frappe.session.user]}},
		)
	if can("PPE Inspection"):
		add(
			"red",
			_("Inspections overdue"),
			count_overdue_inspections(),
			{"report": "PPE Inspection Schedule", "filters": {"check_status": "Overdue"}},
		)
	if can("PPE Assignment"):
		add(
			"yellow",
			_("PPE due for replacement or expired"),
			count_holdings(("Due for Replacement", "Expired")),
			{"report": "Employee PPE Holdings", "filters": {"status": ["Due for Replacement", "Expired"]}},
		)
		add(
			"yellow",
			_("Issued PPE not yet acknowledged"),
			frappe.db.count("PPE Assignment", {"docstatus": 1, "acknowledgement_status": "Pending"}),
			{"list": "PPE Assignment", "filters": {"docstatus": 1, "acknowledgement_status": "Pending"}},
		)
	return items


def get_setup_steps(settings):
	"""Only for those who configure the app, and only until it is configured."""
	if not frappe.has_permission("PPE Settings", "write"):
		return []
	steps = [
		(_("Choose the PPE item groups"), bool(settings.ppe_item_groups), {"form": "PPE Settings"}),
		(_("Set company warehouses and accounts"), bool(settings.company_defaults), {"form": "PPE Settings"}),
		(_("Define at least one PPE Kit"), bool(frappe.db.count("PPE Kit")), {"list": "PPE Kit"}),
		(_("Add an inspection checklist"), bool(frappe.db.count("PPE Inspection Template")), {"list": "PPE Inspection Template"}),
		(_("Review the replacement reasons"), bool(settings.replacement_reasons), {"form": "PPE Settings"}),
	]
	if all(done for _label, done, _route in steps):
		return []
	return [{"label": label, "done": done, "route": route} for label, done, route in steps]
