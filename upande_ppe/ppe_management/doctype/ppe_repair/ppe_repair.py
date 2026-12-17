# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""PPE Repair: items out for repair and back, with materials used, repair cost
and, where the reason allows, cost recovery from the employee."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, cint, flt, get_link_to_form, getdate, now_datetime

from upande_ppe.ppe_management.charges import open_charge, refresh_charge
from upande_ppe.ppe_management.doctype.ppe_cleaning.ppe_cleaning import (
	biometric_receipt,
	compute_status,
	get_doc_for_action,
	holdings_on_open_docs,
	item_group_with_descendants,
	make_replacement_draft,
	mark_overdue_for,
	parse_rows,
	save_action,
	validate_holding_rows,
	validate_not_on_other_doc,
	parse_return_rows,
	validate_service,
)
from upande_ppe.ppe_management.utils import (
	clear_for_amendment,
	validate_after_joining,
	get_employee_holdings,
	get_holding,
	get_previous_holding_status,
	is_enabled,
	log_event,
	set_holding_status,
	validate_reason,
)

REPAIRABLE_STATUSES = ("In Use", "In Cleaning", "Due for Replacement")
CLOSED_LINES = ("Returned", "Beyond Repair")
OPEN_DOC_STATUSES = ("Sent for Repair", "In Repair", "Ready for Return", "Partly Returned")
DEFAULT_TURNAROUND_DAYS = 7


class PPERepair(Document):
	def insert(self, *args, **kwargs):
		# Before Frappe validates links, so an amendment never carries the cancelled original's requests
		clear_for_amendment(self)
		return super().insert(*args, **kwargs)

	def validate(self):
		if not is_enabled("enable_ppe_repair"):
			frappe.throw(_("PPE Repair is switched off in PPE Settings > Cleaning & Repair."), title=_("Repair Disabled"))
		# Procurement may choose the supplier later, on the Purchase Order
		validate_service(self, "repaired_by", "repairer", provider_required=False)
		if not self.expected_return_date:
			self.expected_return_date = add_days(self.repair_date, DEFAULT_TURNAROUND_DAYS)
		if getdate(self.expected_return_date) < getdate(self.repair_date):
			frappe.throw(_("Expected Return Date cannot be before the Repair Date."))
		validate_after_joining(self.employee, self.repair_date, "Repair Date")
		self.validate_employee_lines()
		validate_holding_rows(self, REPAIRABLE_STATUSES, "PPE Repair")
		validate_not_on_other_doc(self, CLOSED_LINES)
		self.validate_lines()
		self.validate_materials()
		refresh_charge(self)
		self.set_status()

	def validate_lines(self):
		for d in self.items:
			reason = validate_reason(d.reason, _("Row {0}").format(d.idx), allow_disabled=self.docstatus == 1)
			if cint(d.applicable_to_cost_recovery) and reason and not reason["applicable_to_cost_recovery"]:
				frappe.throw(
					_("Row {0}: reason {1} is not applicable to cost recovery.").format(d.idx, frappe.bold(d.reason)),
					title=_("Not Chargeable"),
				)
			if not (d.fault_description or "").strip():
				frappe.throw(_("Row {0}: describe the fault.").format(d.idx))
			if cint(d.extend_expiry_days) < 0:
				frappe.throw(_("Row {0}: Extend Expiry cannot be negative.").format(d.idx))

	def validate_materials(self):
		for m in self.materials:
			if flt(m.qty) <= 0:
				frappe.throw(_("Materials row {0}: Qty must be more than zero.").format(m.idx))
			if frappe.get_cached_value("Warehouse", m.warehouse, "company") != self.company:
				frappe.throw(_("Materials row {0}: warehouse {1} belongs to another company.").format(m.idx, m.warehouse))

	def validate_employee_lines(self):
		"""One repair per employee: every line is their PPE, so the cost and any recovery are theirs."""
		others = [
			str(d.idx)
			for d in self.items
			if d.ppe_assignment and frappe.db.get_value("PPE Assignment", d.ppe_assignment, "employee") != self.employee
		]
		if others:
			frappe.throw(
				_("Rows {0} belong to another employee. Use a separate PPE Repair for each employee.").format(", ".join(others)),
				title=_("One Employee per Repair"),
			)
		for d in self.items:
			d.employee = self.employee
			d.employee_name = self.employee_name

	def on_submit(self):
		for d in self.items:
			d.db_set("line_status", "Sent for Repair", update_modified=False)
			set_holding_status(
				d.ppe_assignment_item, "In Repair", reference=self, event=_("Sent for repair"), remarks=d.fault_description
			)
			if d.source == "Cleaning" and d.source_reference:
				link_cleaning_row(d, self.name, "Sent for Repair")
		self.set_status(update=True)

	def before_cancel(self):
		"""Cancelling undoes what the repair posted: unpaid recovery and its materials entry. The
		service request and any temporary cover only point here."""
		from upande_ppe.ppe_management.charges import release_recovery
		from upande_ppe.ppe_management.stock import CANCEL_IGNORED, reverse_owned_entries

		self.ignore_linked_doctypes = (*CANCEL_IGNORED, "PPE Assignment", "PPE Cleaning", "PPE Inspection", "Purchase Invoice")
		release_recovery(self)
		reverse_owned_entries(self)

	def on_cancel(self):
		for d in self.items:
			if d.replacement_assignment and frappe.db.get_value("PPE Assignment", d.replacement_assignment, "docstatus") == 0:
				frappe.delete_doc("PPE Assignment", d.replacement_assignment, ignore_permissions=True)
			set_holding_status(
				d.ppe_assignment_item,
				get_previous_holding_status(d.ppe_assignment_item, "In Repair"),
				reference=self,
				event=_("Repair cancelled"),
			)
			if d.source == "Cleaning" and d.source_reference:
				link_cleaning_row(d, None, "Cleaned")
		self.set_status(update=True)

	def on_trash(self):
		for d in self.items:
			if d.source == "Cleaning" and d.source_reference:
				link_cleaning_row(d, None, "Cleaned")

	def set_status(self, update=False):
		status = compute_status(self, repair_status)
		if status == "In Repair" and self.repair_completed:
			status = "Ready for Return"
		if update:
			self.db_set("status", status, update_modified=False)
		else:
			self.status = status

	# ── cost recovery hooks (see charges.py) ─────────────────────────────────

	def get_chargeable_lines(self):
		return [d for d in self.items if cint(d.applicable_to_cost_recovery) and d.repair_outcome == "Repaired"]

	def get_charge_amount(self):
		return sum(flt(d.line_cost) for d in self.get_chargeable_lines())


@frappe.whitelist()
def get_repairable_holdings(employee, company, item_code=None, item_group=None, exclude_parent=None):
	"""The employee's issued PPE that can go for repair, narrowed by item."""
	frappe.has_permission("PPE Repair", "write", throw=True)
	from upande_ppe.ppe_management.utils import get_ppe_item_groups

	holdings = get_employee_holdings(
		employee=employee,
		statuses=REPAIRABLE_STATUSES,
		item_groups=item_group_with_descendants(item_group) if item_group else (get_ppe_item_groups() or None),
		filters={"company": company},
	)
	if item_code:
		items = {item_code, *frappe.get_all("Item", filters={"variant_of": item_code}, pluck="name")}
		holdings = [h for h in holdings if h.item_code in items]
	elsewhere = holdings_on_open_docs("PPE Repair", exclude_parent, CLOSED_LINES)
	return [h for h in holdings if h.ppe_assignment_item not in elsewhere]


def repair_status(lines):
	if lines and all(s in CLOSED_LINES for s in lines):
		return "Returned to Employee"
	if "Returned" in lines:
		return "Partly Returned"
	if any(s != "Sent for Repair" for s in lines):
		return "In Repair"
	return "Sent for Repair"


def link_cleaning_row(repair_row, repair_name, cleaning_line_status):
	"""Keep the source cleaning row in step; a row already returned stays Returned."""
	row = frappe.db.get_value(
		"PPE Cleaning Item",
		{"parent": repair_row.source_reference, "ppe_assignment_item": repair_row.ppe_assignment_item},
		["name", "line_status"],
		as_dict=True,
	)
	if not row:
		return
	values = {"ppe_repair": repair_name}
	if row.line_status != "Returned":
		values["line_status"] = cleaning_line_status
	frappe.db.set_value("PPE Cleaning Item", row.name, values, update_modified=False)


# ── actions ──────────────────────────────────────────────────────────────────


@frappe.whitelist()
def receive_for_repair(name, rows):
	doc = get_doc_for_action("PPE Repair", name)
	rows, by_name = parse_rows(doc, rows)
	given = {r.name: r for r in rows}
	pending = [d for d in doc.items if d.line_status == "Sent for Repair"]
	if not pending:
		frappe.throw(_("Nothing is waiting to be received."))
	missing = [str(d.idx) for d in pending if not (given.get(d.name) or {}).get("received_condition")]
	if missing:
		frappe.throw(_("Confirm the fault on every row (missing: rows {0}).").format(", ".join(missing)))
	extra = 0
	for d in pending:
		r = given[d.name]
		if r.received_condition not in ("As Described", "Extra Damage Noted"):
			frappe.throw(_("Row {0}: choose As Described or Extra Damage Noted.").format(d.idx))
		if r.received_condition == "Extra Damage Noted" and not (r.get("received_remarks") or r.get("received_photo")):
			frappe.throw(_("Row {0}: describe or photograph the extra damage.").format(d.idx))
		d.received_condition = r.received_condition
		d.received_remarks = r.get("received_remarks")
		d.received_photo = r.get("received_photo")
		d.received_on = now_datetime()
		d.line_status = "In Repair"
		if r.received_condition == "Extra Damage Noted":
			extra += 1
			log_event(
				_("Extra damage noted at receipt for repair"),
				"Holding",
				reference=doc,
				holding=get_holding(d.ppe_assignment_item),
				remarks=d.received_remarks,
			)
	log_event(_("Received for repair"), "Holding", reference=doc, qty=len(pending))
	save_action(doc, _("Received for repair"), _("{0} rows, {1} with extra damage").format(len(pending), extra))
	return doc.as_dict()


@frappe.whitelist()
def set_outcome(name, rows):
	doc = get_doc_for_action("PPE Repair", name)
	if doc.repair_completed:
		frappe.throw(_("The repair is already complete."))
	rows, by_name = parse_rows(doc, rows)
	repaired = beyond = 0
	for r in rows:
		d = by_name[r.name]
		if d.line_status not in ("In Repair", "Repaired"):
			frappe.throw(_("Row {0} is {1}; receive it for repair first.").format(d.idx, _(d.line_status)))
		if cint(r.get("extend_expiry_days")) < 0:
			frappe.throw(_("Row {0}: Extend Expiry cannot be negative.").format(d.idx))
		d.repair_remarks = r.get("repair_remarks")
		d.photo_after = r.get("photo_after") or d.photo_after
		if r.repair_outcome == "Repaired":
			d.repair_outcome = d.line_status = "Repaired"
			d.extend_expiry_days = cint(r.get("extend_expiry_days"))
			repaired += 1
		elif r.repair_outcome == "Beyond Repair":
			if not (d.repair_remarks or "").strip():
				frappe.throw(_("Row {0}: say why the item is beyond repair.").format(d.idx))
			d.repair_outcome = d.line_status = "Beyond Repair"
			d.extend_expiry_days = 0
			note = _("Beyond repair ({0}): {1}").format(doc.name, d.repair_remarks)
			d.replacement_assignment = make_replacement_draft(d.ppe_assignment_item, d.reason, doc, note)
			set_holding_status(
				d.ppe_assignment_item, "Due for Replacement", reference=doc, event=_("Beyond repair"), remarks=d.repair_remarks
			)
			beyond += 1
		else:
			frappe.throw(_("Row {0}: choose Repaired or Beyond Repair.").format(d.idx))
	save_action(doc, _("Repair outcome recorded"), _("{0} repaired, {1} beyond repair").format(repaired, beyond))
	return doc.as_dict()


@frappe.whitelist()
def complete_repair(name):
	from upande_ppe.ppe_management.stock import make_stock_entry

	doc = get_doc_for_action("PPE Repair", name)
	if doc.repair_completed:
		frappe.throw(_("The repair is already complete."))
	undecided = [str(d.idx) for d in doc.items if not d.repair_outcome]
	if undecided:
		frappe.throw(_("Record Repaired or Beyond Repair on rows {0} first.").format(", ".join(undecided)))

	if doc.materials:
		se = make_stock_entry(
			"PPE Repair Materials",
			doc.company,
			link_issue_requests(doc, [{"item_code": m.item_code, "qty": m.qty, "s_warehouse": m.warehouse} for m in doc.materials]),
			doc,
			remarks=_("Materials used on {0}").format(doc.name),
		)
		doc.stock_entry = se.name
		for m, line in zip(doc.materials, se.items, strict=False):
			m.rate = flt(line.valuation_rate or line.basic_rate)
			m.amount = flt(line.amount)
		log_event(_("Repair materials issued"), "Stock", reference=doc, amount=sum(flt(m.amount) for m in doc.materials), remarks=se.name)

	repaired = [d for d in doc.items if d.repair_outcome == "Repaired"]
	repaired_qty = sum(flt(d.qty or 1) for d in repaired)
	doc.material_cost = sum(flt(m.amount) for m in doc.materials)
	service_cost, supplier = (None, None)
	if doc.service_request and frappe.db.get_value("Material Request", doc.service_request, "docstatus") == 1:
		from upande_ppe.ppe_management.stock import repair_service_cost

		service_cost, supplier = repair_service_cost(doc.name, doc.service_request)
	if supplier and not doc.service_provider:
		doc.service_provider = supplier
	if service_cost is not None:
		doc.service_cost = service_cost
	elif doc.purchase_invoice:
		doc.service_cost = flt(frappe.db.get_value("Purchase Invoice", doc.purchase_invoice, "base_net_total"))
	elif doc.repaired_by == "External Service":
		doc.service_cost = flt(doc.service_rate_per_item) * repaired_qty
	else:
		doc.service_cost = 0
	doc.total_repair_cost = flt(doc.material_cost) + flt(doc.service_cost)
	for d in doc.items:
		d.line_cost = flt(doc.total_repair_cost * flt(d.qty or 1) / repaired_qty, 2) if d in repaired and repaired_qty else 0
	doc.repair_completed = 1
	refresh_charge(doc)
	save_action(
		doc,
		_("Repair completed"),
		_("Total cost {0}").format(frappe.format(doc.total_repair_cost, {"fieldtype": "Currency"})),
	)
	log_event(_("Repair completed"), "Holding", reference=doc, amount=doc.total_repair_cost)
	open_charge(doc)
	return doc.as_dict()


@frappe.whitelist()
def return_to_employee(name, rows, cover_action=None, employee=None):
	doc = get_doc_for_action("PPE Repair", name)
	if not doc.repair_completed:
		frappe.throw(_("Complete the repair first, so materials and cost are recorded."))
	lines = parse_return_rows(doc, rows, "Repaired", doc.employee)
	employee = doc.employee
	receipt = biometric_receipt(employee)
	now = now_datetime()
	for d, condition, remarks in lines:
		d.return_condition = condition
		d.return_remarks = remarks
		d.returned_on = now
		d.line_status = "Returned"
		if cint(d.extend_expiry_days) > 0:
			extend_expiry(doc, d)
		set_holding_status(
			d.ppe_assignment_item,
			"In Use",
			reference=doc,
			event=_("Returned from repair"),
			remarks=" ".join(filter(None, [_(condition), remarks, _("Biometric {0}").format(receipt) if receipt else None])),
		)
	save_action(
		doc,
		_("Returned to employee"),
		_("{0}: {1}").format(doc.employee_name, ", ".join(f"{d.item_name or d.item_code} ({_(c)})" for d, c, _r in lines)),
	)
	settle_covers(doc, employee, cover_action)
	return doc.as_dict()


COVER_ACTIONS = ("Return Cover", "Keep Cover")


def settle_covers(doc, employee, action):
	"""With the own item back, the temporary cover goes back to the store or stays with the employee."""
	from upande_ppe.ppe_management.doctype.ppe_assignment.ppe_assignment import (
		keep_temporary_cover,
		open_covers,
		return_temporary_cover,
	)

	if action not in COVER_ACTIONS:
		return
	fn = return_temporary_cover if action == "Return Cover" else keep_temporary_cover
	for cover in open_covers(doc.name, employee):
		fn(cover.name, remarks=_("Own item back from {0}").format(doc.name))


@frappe.whitelist()
def get_open_covers(name):
	from upande_ppe.ppe_management.doctype.ppe_assignment.ppe_assignment import open_covers

	frappe.has_permission("PPE Repair", "read", doc=name, throw=True)
	return open_covers(name)


# ── material requests ────────────────────────────────────────────────────────

REQUEST_PURPOSES = ("Material Issue", "Purchase")


@frappe.whitelist()
def get_request_lines(name, purpose):
	"""Suggested lines: materials for issue; for purchase, the material shortfall plus the
	external repair service."""
	doc = get_doc_for_action("PPE Repair", name)
	lines = []
	for m in doc.materials:
		qty = flt(m.qty)
		if purpose == "Purchase":
			actual = flt(frappe.db.get_value("Bin", {"item_code": m.item_code, "warehouse": m.warehouse}, "actual_qty"))
			qty = max(qty - max(actual, 0), 0)
		if qty:
			lines.append({"item_code": m.item_code, "qty": qty, "warehouse": m.warehouse})
	service_item = frappe.db.get_single_value("PPE Settings", "repair_service_item")
	if purpose == "Purchase" and doc.repaired_by == "External Service" and service_item and not open_service_request(doc):
		lines.append(
			{
				"item_code": service_item,
				"qty": sum(flt(d.qty or 1) for d in doc.items if d.line_status not in CLOSED_LINES) or len(doc.items),
				"rate": flt(doc.service_rate_per_item),
			}
		)
	return lines


@frappe.whitelist()
def make_material_request(name, purpose, items, schedule_date=None):
	"""A draft Material Request (store issue or purchase) for this repair, for the user to finish."""
	from upande_ppe.ppe_management.stock import make_repair_request

	doc = get_doc_for_action("PPE Repair", name)
	if purpose not in REQUEST_PURPOSES:
		frappe.throw(_("Purpose must be Material Issue or Purchase."))
	items = [frappe._dict(i) for i in frappe.parse_json(items) if i.get("item_code") and flt(i.get("qty")) > 0]
	if not items:
		frappe.throw(_("Add at least one item with a quantity."))
	for i in items:
		if purpose == "Material Issue" and not i.warehouse:
			frappe.throw(_("Set the warehouse to issue {0} from.").format(frappe.bold(i.item_code)))
	service_item = frappe.db.get_single_value("PPE Settings", "repair_service_item")
	service_lines = [i for i in items if purpose == "Purchase" and service_item and i.item_code == service_item]
	if service_lines and open_service_request(doc):
		frappe.throw(_("The repair service is already on {0}.").format(get_link_to_form("Material Request", doc.service_request)))
	mr = make_repair_request(doc, purpose, items, schedule_date)
	if service_lines:
		doc.db_set("service_request", mr)
	log_event(
		_("Material Request raised") if purpose == "Material Issue" else _("Purchase request raised"),
		"Stock",
		reference=doc,
		remarks=mr,
	)
	return mr


def open_service_request(doc):
	"""The repair's service request, unless it was cancelled or deleted."""
	if doc.service_request and frappe.db.get_value("Material Request", doc.service_request, "docstatus") in (0, 1):
		return doc.service_request
	return None


@frappe.whitelist()
def make_service_request(names, schedule_date=None):
	"""One purchase request for the repair service of several external repairs (one line each),
	so procurement can order it from one supplier."""
	from upande_ppe.ppe_management.stock import make_repair_service_request

	frappe.has_permission("PPE Repair", "write", throw=True)
	frappe.has_permission("Material Request", "create", throw=True)
	names = frappe.parse_json(names) if isinstance(names, str) else names
	service_item = frappe.db.get_single_value("PPE Settings", "repair_service_item")
	if not service_item:
		frappe.throw(
			_("Set the Repair Service Item in PPE Settings > Cleaning & Repair first."), title=_("Repair Service Item Needed")
		)
	repairs, problems = [], []
	for name in names or []:
		doc = frappe.get_doc("PPE Repair", name)
		doc.check_permission("read")
		if doc.docstatus != 1:
			problems.append(_("{0} is not submitted").format(name))
		elif doc.repaired_by != "External Service":
			problems.append(_("{0} is repaired internally").format(name))
		elif doc.repair_completed:
			problems.append(_("{0} is already complete").format(name))
		elif open_service_request(doc):
			problems.append(_("{0} is already on {1}").format(name, doc.service_request))
		else:
			repairs.append(doc)
	if problems:
		frappe.throw("<br>".join(problems), title=_("Cannot Request These Repairs"))
	if not repairs:
		frappe.throw(_("Pick at least one repair."))
	if len({r.company for r in repairs}) > 1:
		frappe.throw(_("Pick repairs of one company."))
	mr = make_repair_service_request(repairs, service_item, schedule_date)
	for doc in repairs:
		doc.db_set("service_request", mr)
		log_event(_("Repair service requested"), "Stock", reference=doc, remarks=mr)
	return mr


def link_issue_requests(doc, se_lines):
	"""Fill this repair's submitted issue requests from the materials stock entry, item by item."""
	mri = frappe.qb.DocType("Material Request Item")
	mr = frappe.qb.DocType("Material Request")
	open_lines = (
		frappe.qb.from_(mri)
		.join(mr)
		.on(mri.parent == mr.name)
		.select(mri.name, mri.parent, mri.item_code, (mri.stock_qty - mri.ordered_qty).as_("pending"))
		.where(
			(mr.docstatus == 1)
			& (mr.material_request_type == "Material Issue")
			& (mri.ppe_document_type == "PPE Repair")
			& (mri.ppe_document == doc.name)
			& (mr.status.notin(["Stopped", "Cancelled"]))
		)
		.orderby(mr.creation)
	).run(as_dict=True)
	for line in se_lines:
		match = next((o for o in open_lines if o.item_code == line["item_code"] and flt(o.pending) > 0), None)
		if match:
			line["material_request"], line["material_request_item"] = match.parent, match.name
			match.pending = flt(match.pending) - flt(line["qty"])
	return se_lines


def extend_expiry(doc, row):
	days = cint(row.extend_expiry_days)
	h = get_holding(row.ppe_assignment_item)
	if not h.expiry_date:
		return
	new_expiry = add_days(h.expiry_date, days)
	frappe.db.set_value("PPE Assignment Item", h.name, "expiry_date", new_expiry, update_modified=False)
	from upande_ppe.ppe_management.inspection_plan import shift_planned

	shift_planned(h.name, days)
	log_event(
		_("Expiry extended after repair"),
		"Holding",
		reference=doc,
		holding=h,
		remarks=_("{0} → {1} (+{2} days)").format(h.expiry_date, new_expiry, days),
	)


def mark_overdue():
	mark_overdue_for("PPE Repair", OPEN_DOC_STATUSES)
