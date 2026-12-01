# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, add_months, cint, get_link_to_form, getdate, nowdate

from upande_ppe.ppe_management.doctype.ppe_cleaning.ppe_cleaning import (
	CLOSED_LINES,
	add_holdings,
	holdings_on_open_docs,
	item_group_with_descendants,
	validate_service,
)
from upande_ppe.ppe_management.utils import item_with_sizes
from upande_ppe.ppe_management.utils import get_employee_holdings, is_enabled, log_event

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


class PPECleaningRoster(Document):
	def validate(self):
		if not is_enabled("enable_ppe_cleaning"):
			frappe.throw(_("PPE Cleaning is switched off in PPE Settings > Cleaning & Repair."), title=_("Cleaning Disabled"))
		validate_service(self, "cleaned_by", "cleaner")
		if cint(self.turnaround_days) < 0 or cint(self.create_days_before) < 0:
			frappe.throw(_("Turnaround and Create Days Before cannot be negative."))
		if not self.lines:
			frappe.throw(_("Add at least one line saying who and what this roster covers."))
		self.next_collection_date = next_collection_date(self)

	def get_matching_holdings(self):
		holdings, seen = [], set()
		for line in self.lines:
			groups = item_group_with_descendants(line.item_group) if line.item_group else None
			for h in get_employee_holdings(
				employee=line.employee or None,
				statuses=("In Use",),
				item_groups=groups,
				items=item_with_sizes(line.get("item_code")),
				filters={"company": self.company, "department": line.department, "designation": line.designation},
			):
				if h.ppe_assignment_item not in seen:
					seen.add(h.ppe_assignment_item)
					holdings.append(h)
		return holdings

	def make_cleaning(self, collection_date):
		"""Draft PPE Cleaning for one roster run; None when nothing matches."""
		doc = frappe.new_doc("PPE Cleaning")
		doc.company = self.company
		doc.ppe_cleaning_roster = self.name
		doc.collection_date = collection_date
		doc.expected_return_date = add_days(collection_date, cint(self.turnaround_days))
		doc.cleaned_by = self.cleaned_by
		doc.cleaner = self.cleaner
		doc.service_provider = self.service_provider
		doc.rate_per_item = self.rate_per_item
		add_holdings(doc, self.get_matching_holdings(), exclude=holdings_on_open_docs("PPE Cleaning", None, CLOSED_LINES))
		if not doc.items:
			return None
		doc.flags.ignore_permissions = True
		doc.insert()
		log_event(_("Cleaning drafted from roster"), "Holding", reference=doc, qty=len(doc.items), remarks=self.name)
		self.notify_cleaner(doc)
		return doc

	def notify_cleaner(self, cleaning):
		user = self.cleaner and frappe.db.get_value("Employee", self.cleaner, "user_id")
		if not user:
			return
		from upande_ppe.ppe_management.tasks import notify

		notify(
			{user},
			_("PPE cleaning collection on {0}").format(frappe.format(cleaning.collection_date, "Date")),
			_("{0} items from roster {1}.").format(len(cleaning.items), self.roster_name),
			"PPE Cleaning",
			cleaning.name,
		)

	def advance(self, collection_date):
		self.db_set("last_collection_date", collection_date, update_modified=False)
		self.last_collection_date = collection_date
		self.db_set("next_collection_date", next_collection_date(self), update_modified=False)


def next_on_weekday(date, weekday):
	"""`date` itself if it falls on `weekday`, else the next one."""
	date = getdate(date)
	return add_days(date, (weekday - date.weekday()) % 7)


def step(date, frequency, weekday):
	if frequency == "Fortnightly":
		return next_on_weekday(add_days(date, 14), weekday)
	if frequency == "Monthly":
		return next_on_weekday(add_months(date, 1), weekday)
	return next_on_weekday(add_days(date, 1), weekday)


def next_collection_date(roster, today=None):
	today = getdate(today or nowdate())
	weekday = WEEKDAYS.index(roster.collection_day or "Monday")
	if not roster.last_collection_date:
		return next_on_weekday(today, weekday)
	date = step(getdate(roster.last_collection_date), roster.frequency, weekday)
	# Runs missed while the job was down are skipped rather than created late
	while date < today:
		date = step(date, roster.frequency, weekday)
	return date


def create_roster_drafts():
	today = getdate(nowdate())
	for name in frappe.get_all("PPE Cleaning Roster", filters={"enabled": 1}, pluck="name"):
		roster = frappe.get_doc("PPE Cleaning Roster", name)
		collection = getdate(roster.next_collection_date or next_collection_date(roster))
		if today < add_days(collection, -cint(roster.create_days_before)):
			continue
		if not frappe.db.exists(
			"PPE Cleaning", {"ppe_cleaning_roster": name, "collection_date": collection, "docstatus": ["<", 2]}
		):
			roster.make_cleaning(collection)
		roster.advance(collection)


@frappe.whitelist()
def run_now(name):
	"""Draft the next run straight away, whatever Create Days Before says."""
	roster = frappe.get_doc("PPE Cleaning Roster", name)
	roster.check_permission("write")
	collection = getdate(roster.next_collection_date or next_collection_date(roster))
	existing = frappe.db.get_value(
		"PPE Cleaning", {"ppe_cleaning_roster": name, "collection_date": collection, "docstatus": ["<", 2]}
	)
	if existing:
		frappe.throw(
			_("{0} already covers the collection on {1}.").format(
				get_link_to_form("PPE Cleaning", existing), frappe.format(collection, "Date")
			)
		)
	doc = roster.make_cleaning(collection)
	if not doc:
		frappe.throw(_("No In Use holdings match this roster."))
	roster.advance(collection)
	return doc.name


@frappe.whitelist()
def preview(name):
	roster = frappe.get_doc("PPE Cleaning Roster", name)
	roster.check_permission("read")
	holdings = roster.get_matching_holdings()
	return {
		"items": len(holdings),
		"employees": len({h.employee for h in holdings}),
		"next_collection_date": roster.next_collection_date,
	}
