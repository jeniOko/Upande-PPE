# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import json
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, get_link_to_form, getdate, strip_html

from upande_ppe.ppe_management.doctype.ppe_kit.ppe_kit import get_kit_lines as get_merged_kit_lines
from upande_ppe.ppe_management.doctype.ppe_kit.ppe_kit import get_matching_kits
from upande_ppe.ppe_management.utils import drop_blank_rows, item_label
from upande_ppe.ppe_management.utils import (
	clear_for_amendment,
	dimension_values,
	validate_after_joining,
	add_comment,
	get_company_defaults,
	get_employee_holdings,
	get_reason,
	log_event,
	validate_ppe_items,
	validate_reason,
)

EMPLOYEE_FILTERS = ("department", "designation", "branch", "gender")


class BulkPPEAssignment(Document):
	def insert(self, *args, **kwargs):
		# Before Frappe validates links, so an amendment never carries the cancelled original's requests
		clear_for_amendment(self)
		return super().insert(*args, **kwargs)

	def validate(self):
		if not self.issue_warehouse:
			self.issue_warehouse = get_company_defaults(self.company).get("issue_warehouse")
		self.validate_items()
		self.set_sizes()
		self.validate_opening()
		self.set_totals()
		if self.docstatus == 0:
			self.status = "Draft"

	def validate_items(self):
		validate_ppe_items(self.items)
		employees = {d.employee for d in self.items}
		active = {
			e.name: e
			for e in frappe.get_all(
				"Employee",
				filters={"name": ["in", list(employees) or [""]]},
				fields=["name", "status", "company"],
			)
		}
		seen = set()
		for d in self.items:
			emp = active.get(d.employee)
			if not emp or emp.status != "Active":
				frappe.throw(_("Row {0}: employee {1} is not active.").format(d.idx, d.employee))
			if emp.company != self.company:
				frappe.throw(_("Row {0}: employee {1} belongs to {2}.").format(d.idx, d.employee, emp.company))
			validate_after_joining(d.employee, self.posting_date, "Posting Date", _("Row {0}").format(d.idx))
			if flt(d.qty) <= 0:
				frappe.throw(_("Row {0}: Qty must be more than zero.").format(d.idx))
			if d.replacement_reason:
				validate_reason(d.replacement_reason, _("Row {0}").format(d.idx), allow_disabled=self.docstatus == 1)
			elif self.assignment_type == "Replacement":
				frappe.throw(_("Row {0}: replacement lines need a Replacement Reason.").format(d.idx))
			key = (d.employee, d.item_code, d.replaces or "")
			if key in seen:
				frappe.throw(_("Row {0}: {1} is listed twice for {2}.").format(d.idx, d.item_code, d.employee_name or d.employee))
			seen.add(key)

	def validate_opening(self):
		"""Is Opening = Yes: PPE issued before this system, one opening assignment per employee."""
		if self.is_opening != "Yes" or self.docstatus != 0:
			return
		from upande_ppe.ppe_management.utils import get_settings

		if not cint(get_settings().allow_opening_entries):
			frappe.throw(
				_("Opening entries are switched off in PPE Settings > Issue & Replacement."), title=_("Opening Entries Off")
			)
		if not frappe.permissions.get_role_permissions(frappe.get_meta("PPE Assignment")).get("submit"):
			frappe.throw(_("You need Submit permission on PPE Assignment to record opening entries."), frappe.PermissionError)
		if self.assignment_type == "Replacement":
			frappe.throw(_("An opening entry records what employees hold; choose Initial Issue or Additional Issue."))
		missing = [str(d.idx) for d in self.items if not d.issue_date]
		if missing:
			frappe.throw(
				_("Enter the date each item was issued on rows {0}.").format(", ".join(missing)), title=_("Issue Date Needed")
			)
		for d in self.items:
			if getdate(d.issue_date) > getdate(self.posting_date):
				frappe.throw(_("Row {0}: the issue date cannot be after the Posting Date.").format(d.idx))
			validate_after_joining(d.employee, d.issue_date, "Issue Date", _("Row {0}").format(d.idx))
		from upande_ppe.ppe_management.serials import validate_bulk_opening_serials

		validate_bulk_opening_serials(self)
		# One opening entry per employee: what they held before go-live is recorded once
		existing = frappe.get_all(
			"PPE Assignment",
			filters={"employee": ["in", list({d.employee for d in self.items})], "is_opening": "Yes", "docstatus": ["<", 2]},
			fields=["name", "employee", "employee_name"],
		)
		if existing:
			frappe.throw(
				_("These employees already have an opening entry:")
				+ "<br>"
				+ "<br>".join(f"{e.employee_name or e.employee}: {get_link_to_form('PPE Assignment', e.name)}" for e in existing)
				+ "<br><br>"
				+ _("Remove them here, or add the missing items to their existing opening entry."),
				title=_("Opening Entry Exists"),
			)

	def set_totals(self):
		# Rows the Get buttons add show their item name before the first save
		for d in self.items:
			if d.item_code and not d.item_name:
				d.item_name = frappe.get_cached_value("Item", d.item_code, "item_name")
		self.total_employees = len({d.employee for d in self.items})
		self.total_qty = sum(flt(d.qty) for d in self.items)

	def before_submit(self):
		self.validate_opening()
		# Sized lines with no size on record for the employee wait on their template
		unsized = [
			_("Row {0}: {1} ({2})").format(d.idx, item_label(d.item_code), d.employee_name or d.employee)
			for d in self.items
			if frappe.get_cached_value("Item", d.item_code, "has_variants")
		]
		if unsized:
			frappe.throw(
				_("Pick the size for:") + "<br>" + "<br>".join(unsized[:30]) + ("<br>…" if len(unsized) > 30 else "")
				+ "<br><br>" + _("Use Choose Sizes above the table."),
				title=_("Size Required"),
			)

	def on_submit(self):
		self.db_set("status", "In Progress")
		log_event(
			_("Bulk opening entry recorded") if self.is_opening == "Yes" else _("Bulk assignment approved"),
			"Approval",
			reference=self,
			qty=self.total_qty,
		)
		frappe.enqueue(
			process_bulk,
			name=self.name,
			queue="long",
			timeout=3000,
			enqueue_after_commit=True,
			now=frappe.flags.in_test,
		)

	def before_cancel(self):
		"""Cancelling the batch cancels its consolidated issue entries (those issuing only this
		batch's assignments), then each assignment undoes the rest of what it posted (on_cancel)."""
		from upande_ppe.ppe_management.stock import CANCEL_IGNORED, cancel_ppe_stock_entry

		self.ignore_linked_doctypes = (*CANCEL_IGNORED, "PPE Assignment")
		ours = set(frappe.get_all("PPE Assignment", filters={"bulk_ppe_assignment": self.name}, pluck="name"))
		if not ours:
			return
		entries = frappe.get_all(
			"Stock Entry Detail",
			filters={"ppe_assignment": ["in", list(ours)], "docstatus": 1, "parenttype": "Stock Entry"},
			pluck="parent",
			distinct=True,
		)
		for name in entries:
			if frappe.db.get_value("Stock Entry", name, "stock_entry_type") != "PPE Issue":
				continue
			on_entry = set(
				frappe.get_all("Stock Entry Detail", filters={"parent": name, "ppe_assignment": ["is", "set"]}, pluck="ppe_assignment")
			)
			if on_entry <= ours:
				cancel_ppe_stock_entry(name)

	def on_cancel(self):
		from upande_ppe.ppe_management.stock import PPE_DOCTYPES

		# The assignments first (each undoes what it posted), then the consolidated requests
		for name in frappe.get_all(
			"PPE Assignment", filters={"bulk_ppe_assignment": self.name, "docstatus": 1}, pluck="name"
		):
			a = frappe.get_doc("PPE Assignment", name)
			a.flags.ignore_permissions = True
			a.cancel()
		for mr in (self.material_request, self.purchase_material_request):
			if mr and frappe.db.get_value("Material Request", mr, "docstatus") == 1:
				doc = frappe.get_doc("Material Request", mr)
				doc.flags.ignore_permissions = True
				doc.ignore_linked_doctypes = PPE_DOCTYPES
				doc.cancel()
		self.db_set("status", "Cancelled")
		log_event(_("Bulk assignment cancelled"), "Approval", reference=self)

	# ── fillers ──────────────────────────────────────────────────────────────

	def set_sizes(self):
		"""Sized lines still on their template take each employee's recorded size, where known."""
		from upande_ppe.ppe_management.sizes import fill_sizes, is_template, line_size

		if self.docstatus == 0:
			by_employee = {}
			for d in self.items:
				if is_template(d.item_code):
					d.template_item = d.template_item or d.item_code
					by_employee.setdefault(d.employee, []).append(d)
			for employee, rows in by_employee.items():
				fill_sizes(employee, rows)
		for d in self.items:
			d.size = line_size(d.item_code, d.size)

	def existing_employees(self):
		return {d.employee for d in self.items}

	@frappe.whitelist()
	def get_employees_and_kits(self):
		drop_blank_rows(self, "items", "item_code")
		filters = {"company": self.company, "status": "Active"}
		for f in EMPLOYEE_FILTERS:
			if self.get(f):
				filters[f] = self.get(f)
		skip = self.existing_employees()
		added, no_kit = 0, []
		for name in frappe.get_all("Employee", filters=filters, pluck="name", order_by="employee_name"):
			if name in skip:
				continue
			emp = frappe.get_doc("Employee", name)
			lines = get_kit_lines(emp, self.company)
			if not lines:
				no_kit.append(emp.employee_name)
				continue
			for line in lines:
				self.append("items", dict(line, employee=name, employee_name=emp.employee_name))
				added += 1
		self.set_totals()
		if no_kit:
			frappe.msgprint(
				_("No kit matches: {0}").format(", ".join(no_kit[:20]) + ("…" if len(no_kit) > 20 else "")),
				indicator="orange",
			)
		return added

	@frappe.whitelist()
	def add_item_to_selected(self, employees, item_code, qty=1, replacement_reason=None):
		drop_blank_rows(self, "items", "item_code")
		employees = frappe.parse_json(employees) if isinstance(employees, str) else employees
		if replacement_reason:
			validate_reason(replacement_reason)
		names = dict(
			frappe.get_all(
				"Employee", filters={"name": ["in", employees or [""]]}, fields=["name", "employee_name"], as_list=True
			)
		)
		from upande_ppe.ppe_management.sizes import fill_sizes, is_template

		template = item_code if is_template(item_code) else None
		for employee in employees:
			row = self.append(
				"items",
				{
					"employee": employee,
					"employee_name": names.get(employee),
					"item_code": item_code,
					"template_item": template,
					"qty": flt(qty) or 1,
					"replacement_reason": replacement_reason,
				},
			)
			if template:
				fill_sizes(employee, [row])
		self.set_totals()
		return len(employees)

	@frappe.whitelist()
	def get_due_replacements(self):
		drop_blank_rows(self, "items", "item_code")
		filters = {"company": self.company}
		for f in ("department", "designation"):
			if self.get(f):
				filters[f] = self.get(f)
		on_table = {d.replaces for d in self.items if d.replaces}
		being_replaced = set(
			frappe.db.sql_list(
				"""select ai.replaces from `tabPPE Assignment Item` ai
				join `tabPPE Assignment` a on a.name = ai.parent
				where ifnull(ai.replaces, '') != '' and a.docstatus < 2"""
			)
		)
		added = 0
		for h in get_employee_holdings(statuses=("Expired", "Due for Replacement"), filters=filters):
			if h.ppe_assignment_item in on_table or h.ppe_assignment_item in being_replaced:
				continue
			row = frappe.db.get_value(
				"PPE Assignment Item", h.ppe_assignment_item, ["template_item", "lifespan_years"], as_dict=True
			)
			self.append(
				"items",
				{
					"employee": h.employee,
					"employee_name": h.employee_name,
					"item_code": h.item_code,
					"qty": h.qty,
					"template_item": row.template_item,
					"lifespan_years": row.lifespan_years,
					"replacement_reason": due_reason(h),
					"replaces": h.ppe_assignment_item,
					"replaces_assignment": h.ppe_assignment,
				},
			)
			added += 1
		if added:
			self.assignment_type = "Replacement"
		self.set_totals()
		return added


def get_kit_lines(emp, company):
	return get_merged_kit_lines(emp, company)[2]


def due_reason(holding):
	if holding.holding_status == "Expired":
		return "End of Life"
	reason = frappe.db.get_value(
		"PPE Inspection",
		{"ppe_assignment_item": holding.ppe_assignment_item, "docstatus": 1, "outcome": "Unfit – Replace"},
		"replacement_reason",
		order_by="inspection_date desc",
	)
	return reason or "Wear and Tear"


# ── background processing ────────────────────────────────────────────────────


def process_bulk(name, retry=False):
	from upande_ppe.ppe_management.tasks import submit_preapproved

	bulk = frappe.get_doc("Bulk PPE Assignment", name)
	wanted = ("Pending", "Failed") if retry else ("Pending",)
	by_employee = {}
	for d in bulk.items:
		if d.row_status in wanted or not d.row_status:
			by_employee.setdefault(d.employee, []).append(d)

	created = []
	total = len(by_employee)
	for i, (employee, rows) in enumerate(by_employee.items(), start=1):
		savepoint = f"ppe_bulk_{i}"
		frappe.db.savepoint(savepoint)
		try:
			a = build_assignment(bulk, employee, rows)
			submit_preapproved(a, approver=frappe.session.user)
			for d in rows:
				frappe.db.set_value(
					d.doctype, d.name, {"row_status": "Created", "created_assignment": a.name, "error": None}
				)
			created.append(a)
		except Exception as e:
			frappe.db.rollback(save_point=savepoint)
			error = strip_html(str(e) or repr(e))[:500]
			for d in rows:
				frappe.db.set_value(d.doctype, d.name, {"row_status": "Failed", "error": error})
			frappe.local.message_log = []
		if not frappe.flags.in_test:
			frappe.db.commit()
		frappe.publish_realtime(
			"ppe_bulk_progress",
			{"name": name, "done": i, "total": total},
			doctype=bulk.doctype,
			docname=bulk.name,
		)

	bulk.reload()
	if created and bulk.is_opening != "Yes":  # opening entries were issued before this system
		make_consolidated_request(bulk, created)

	failed = any(d.row_status == "Failed" for d in bulk.items)
	bulk.db_set("status", "Partly Failed" if failed else "Completed")
	log_event(
		_("Bulk assignment processed"),
		"Approval",
		reference=bulk,
		remarks=_("{0} assignments created, {1} rows failed").format(
			len(created), sum(1 for d in bulk.items if d.row_status == "Failed")
		),
	)
	frappe.publish_realtime("ppe_bulk_progress", {"name": name, "finished": 1}, doctype=bulk.doctype, docname=bulk.name)


def build_assignment(bulk, employee, rows):
	a = frappe.new_doc("PPE Assignment")
	a.employee = employee
	a.company = bulk.company
	a.posting_date = bulk.posting_date
	a.assignment_type = bulk.assignment_type
	a.is_opening = bulk.is_opening or "No"
	a.bulk_ppe_assignment = bulk.name
	a.issue_warehouse = bulk.issue_warehouse
	a.source_doctype = bulk.doctype
	a.source_name = bulk.name
	a.update(dimension_values(bulk))
	kit, base = get_matching_kits(frappe.get_cached_doc("Employee", employee), bulk.company)
	a.ppe_kit = kit or base
	for d in rows:
		reason = get_reason(d.replacement_reason) if d.replacement_reason else None
		a.append(
			"items",
			{
				"item_code": d.item_code,
				"size": d.size,
				"template_item": d.template_item,
				"warehouse": d.warehouse or bulk.issue_warehouse,
				"qty": d.qty,
				"requirement": d.requirement or "Optional",
				"lifespan_years": d.lifespan_years,
				"replacement_reason": d.replacement_reason,
				"applicable_to_cost_recovery": (reason or {}).get("applicable_to_cost_recovery", 0),
				"replaces": d.replaces,
				"replaces_assignment": d.replaces_assignment,
				"mark_for_disposal": d.mark_for_disposal,
				"disposable": d.get("disposable") or 0,
				"issue_date": d.issue_date if a.is_opening == "Yes" else None,
				"rate": flt(d.rate) if a.is_opening == "Yes" else 0,
				"serial_nos": d.get("serial_nos") if a.is_opening == "Yes" else None,
			},
		)
	# The batch was approved once, by whoever submitted (or retries) it
	a.ppe_approver = frappe.session.user
	a.flags.skip_material_request = True
	a.flags.ignore_employee_status = False
	a.flags.ignore_permissions = True
	a.insert()
	return a


def make_consolidated_request(bulk, assignments):
	from upande_ppe.ppe_management.stock import make_material_requests

	frappe.db.savepoint("ppe_bulk_mr")
	try:
		mr, purchase_mr = make_material_requests(assignments, warehouse=bulk.issue_warehouse, company=bulk.company)
	except Exception:
		frappe.db.rollback(save_point="ppe_bulk_mr")
		frappe.log_error(title=_("Bulk PPE Assignment {0}: Material Request failed").format(bulk.name))
		add_comment(bulk, _("The consolidated Material Request could not be created. See the Error Log."))
		return
	if not mr:
		return  # PPE Settings: Do Not Create
	from upande_ppe.ppe_management.approvers import notify_draft_requests

	for a in assignments:
		a.db_set({"material_request": mr, "purchase_material_request": purchase_mr})
	notify_draft_requests(assignments, [mr, purchase_mr])
	if not bulk.material_request:
		bulk.db_set({"material_request": mr, "purchase_material_request": purchase_mr})
	else:
		# A retry raises its own request for the rows that failed first time
		add_comment(bulk, _("Material Request {0} raised for retried rows").format(mr))
	log_event(_("Consolidated Material Request raised"), "Stock", reference=bulk, remarks=mr)


# ── whitelisted ──────────────────────────────────────────────────────────────


@frappe.whitelist()
def retry_failed(name):
	doc = frappe.get_doc("Bulk PPE Assignment", name)
	doc.check_permission("write")
	if doc.docstatus != 1 or doc.status != "Partly Failed":
		frappe.throw(_("Only a submitted bulk assignment with failed rows can be retried."))
	doc.db_set("status", "In Progress")
	frappe.enqueue(
		process_bulk,
		name=name,
		retry=True,
		queue="long",
		timeout=3000,
		enqueue_after_commit=True,
		now=frappe.flags.in_test,
	)
	add_comment(doc, _("Retry of failed rows started"))


@frappe.whitelist()
def print_acknowledgements(name):
	doc = frappe.get_doc("Bulk PPE Assignment", name)
	doc.check_permission("print")
	names = sorted({d.created_assignment for d in doc.items if d.created_assignment})
	if not names:
		frappe.throw(_("No assignments have been created yet."))
	query = urlencode(
		{
			"doctype": "PPE Assignment",
			"name": json.dumps(names),
			"format": "PPE Issue Acknowledgement",
			"no_letterhead": 0,
		}
	)
	return f"/api/method/frappe.utils.print_format.download_multi_pdf?{query}"
