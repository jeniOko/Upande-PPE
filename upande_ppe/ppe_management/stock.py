"""Material Requests and Stock Entries for PPE, and the Stock Entry hooks.

Cost always comes from ERPNext's own valuation, so PPE cost per employee,
designation and department reconciles with the PPE Expense account in the GL.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_link_to_form, getdate, nowdate

from upande_ppe.ppe_management.utils import (
	dimension_values,
	is_other_size,
	validate_after_joining,
	acting_user,
	as_system,
	PPE_STOCK_ENTRY_TYPES,
	add_comment,
	get_company_defaults,
	get_cost_center,
	get_default_cost_center,
	get_holding,
	get_ppe_item_groups,
	get_reason,
	get_settings,
	is_enabled,
	log_event,
	set_holding_status,
)

# ── Material Requests ────────────────────────────────────────────────────────


def stamp_owner(doc):
	"""Created as a system action; the person who triggered it is the owner of record."""
	if acting_user() != doc.owner:
		doc.db_set("owner", acting_user(), update_modified=False)


class RequestFieldsNeeded(frappe.ValidationError):
	"""The Material Request has required fields (often added by another app or a customisation)
	that PPE cannot fill; `fields` describes them so the user can be asked."""

	def __init__(self, fields):
		self.fields = fields
		super().__init__(_("The Material Request needs: {0}").format(", ".join(f["label"] for f in fields)))


NO_INPUT = ("Section Break", "Column Break", "Tab Break", "HTML", "Button", "Table", "Table MultiSelect", "Heading", "Fold")


def missing_request_fields(mr):
	"""Required fields still empty on a built Material Request: header fields, and line fields
	(asked once, applied to every line, keyed items.<fieldname>)."""
	out = {}
	for df in mr.meta.fields:
		if df.reqd and df.fieldtype not in NO_INPUT and not mr.get(df.fieldname):
			out[df.fieldname] = df
	for d in mr.items:
		for df in d.meta.fields:
			if df.reqd and df.fieldtype not in NO_INPUT and not d.get(df.fieldname):
				out[f"items.{df.fieldname}"] = df
	return [
		{
			"fieldname": key,
			"label": (_("Lines: {0}") if key.startswith("items.") else "{0}").format(_(df.label)),
			"fieldtype": df.fieldtype,
			"options": df.options,
		}
		for key, df in out.items()
	]


def apply_request_values(mr, values):
	for key, value in (values or {}).items():
		if value in (None, ""):
			continue
		if key.startswith("items."):
			for d in mr.items:
				d.set(key[6:], value)
		else:
			mr.set(key, value)


def insert_request(mr, values=None):
	"""Insert a built Material Request, after the values the user gave; when required fields are
	still empty, raise RequestFieldsNeeded so the user can be asked for them."""
	apply_request_values(mr, values)
	mr.flags.ignore_permissions = True
	frappe.db.savepoint("ppe_request")
	try:
		mr.insert()
	except frappe.MandatoryError:
		frappe.db.rollback(save_point="ppe_request")
		frappe.clear_messages()
		raise RequestFieldsNeeded(missing_request_fields(mr)) from None
	stamp_owner(mr)


@as_system
def make_material_requests(assignments, warehouse=None, company=None, values=None, action=None):
	"""Store request (and purchase request for any shortfall), drafted or submitted per PPE Settings.
	`values`: fields the user filled in for required fields PPE cannot fill (see RequestFieldsNeeded).
	`action` overrides PPE Settings (a request created by hand when the setting is Do Not Create)."""
	settings = get_settings()
	action = action or settings.material_request_action or "Create and Submit"
	if action == "Do Not Create":
		return None, None
	"""One submitted Material Issue request for the open lines of `assignments`,
	plus a Purchase request for any shortfall in the issue warehouse.

	Returns (material_request, purchase_material_request) names.
	"""
	lines = []
	for a in assignments:
		for d in a.items:
			pending = flt(d.qty) - flt(d.issued_qty)
			if pending > 0:
				lines.append((a, d, pending))
	if not lines:
		return None, None

	first = assignments[0]
	company = company or first.company
	warehouse = warehouse or first.issue_warehouse
	defaults = get_company_defaults(company)
	schedule_date = max(getdate(first.posting_date), getdate(nowdate()))

	mr = frappe.new_doc("Material Request")
	mr.material_request_type = "Material Issue"
	mr.company = company
	mr.transaction_date = nowdate()
	mr.schedule_date = schedule_date
	for a, d, pending in lines:
		mr.append(
			"items",
			{
				"item_code": d.item_code,
				"qty": pending,
				"warehouse": d.get("warehouse") or a.issue_warehouse or warehouse,
				"schedule_date": schedule_date,
				"employee": a.employee,
				"ppe_assignment": a.name,
				"ppe_assignment_item": d.name,
				"cost_center": a.cost_center or get_cost_center(company, a.employee),
				"expense_account": defaults.get("ppe_expense_account"),
				**dimension_values(a),
			},
		)
	# Header warehouse only when every line shares one; otherwise each line keeps its own
	line_warehouses = {d.warehouse for d in mr.items}
	mr.set_warehouse = line_warehouses.pop() if len(line_warehouses) == 1 else None
	insert_request(mr, values)
	if action == "Create and Submit":
		mr.submit()

	purchase_mr = None
	purchase_action = settings.purchase_request_action or "Create and Submit"
	if purchase_action != "Do Not Create":
		purchase_mr = make_shortage_request(mr, submit=purchase_action == "Create and Submit", values=values)
	return mr.name, purchase_mr


@as_system
def make_repair_request(repair, purpose, items, schedule_date=None):
	"""Draft Material Request for a PPE Repair: materials from the store, or a purchase
	(materials short in stock, external repair services)."""
	defaults = get_company_defaults(repair.company)
	schedule_date = getdate(schedule_date or repair.expected_return_date or nowdate())
	schedule_date = max(schedule_date, getdate(nowdate()))
	mr = frappe.new_doc("Material Request")
	mr.material_request_type = purpose
	mr.company = repair.company
	mr.transaction_date = nowdate()
	mr.schedule_date = schedule_date
	for i in items:
		mr.append(
			"items",
			{
				"item_code": i.item_code,
				"qty": flt(i.qty),
				"rate": flt(i.get("rate")),
				"warehouse": i.get("warehouse"),
				"schedule_date": schedule_date,
				"description": i.get("description") or _("For {0}").format(repair.name),
				"ppe_document_type": repair.doctype,
				"ppe_document": repair.name,
				**dimension_values(repair),
				"cost_center": get_cost_center(repair.company, repair.employee),
				"expense_account": defaults.get("ppe_expense_account") if purpose == "Material Issue" else None,
			},
		)
	mr.flags.ignore_permissions = True
	mr.insert()
	stamp_owner(mr)
	return mr.name


@as_system
def make_repair_service_request(repairs, service_item, schedule_date=None):
	"""One draft purchase request for the repair service of several repairs, one line per repair,
	so procurement can buy it from one supplier and each repair keeps its own cost."""
	company = repairs[0].company
	schedule_date = max(getdate(schedule_date or nowdate()), getdate(nowdate()))
	mr = frappe.new_doc("Material Request")
	mr.material_request_type = "Purchase"
	mr.company = company
	mr.transaction_date = nowdate()
	mr.schedule_date = schedule_date
	for r in repairs:
		open_items = [d for d in r.items if d.line_status not in ("Returned", "Beyond Repair")] or r.items
		mr.append(
			"items",
			{
				"item_code": service_item,
				"qty": sum(flt(d.qty or 1) for d in open_items),
				"rate": flt(r.service_rate_per_item),
				"schedule_date": schedule_date,
				"description": _("Repair of {0} for {1} ({2})").format(
					", ".join(d.item_name or d.item_code for d in open_items), r.employee_name, r.name
				),
				"ppe_document_type": r.doctype,
				"ppe_document": r.name,
				"employee": r.employee,
				**dimension_values(r),
				"cost_center": get_cost_center(company, r.employee),
			},
		)
	mr.flags.ignore_permissions = True
	mr.insert()
	stamp_owner(mr)
	return mr.name


def repair_service_cost(repair_name, service_request):
	"""This repair's share of the service: its request line, as billed, else as ordered, else as requested.
	Returns (cost, supplier)."""
	return request_lines_cost(
		{
			"parent": service_request,
			"ppe_document_type": "PPE Repair",
			"ppe_document": repair_name,
			"item_code": frappe.db.get_single_value("PPE Settings", "repair_service_item"),
		}
	)


def request_lines_cost(filters):
	"""Cost of Material Request lines as billed, else as ordered, else as requested; with the
	supplier of the Purchase Order when there is one. Returns (cost, supplier)."""
	lines = frappe.get_all(
		"Material Request Item",
		filters={**filters, "docstatus": 1},
		fields=["name", "amount", "qty", "rate"],
	)
	if not lines:
		return None, None
	names = [l.name for l in lines]
	poi = frappe.qb.DocType("Purchase Order Item")
	po = frappe.qb.DocType("Purchase Order")
	ordered = (
		frappe.qb.from_(poi)
		.join(po)
		.on(poi.parent == po.name)
		.select(poi.name, poi.base_net_amount, po.supplier)
		.where((poi.material_request_item.isin(names)) & (po.docstatus == 1))
	).run(as_dict=True)
	if ordered:
		pii = frappe.qb.DocType("Purchase Invoice Item")
		pi = frappe.qb.DocType("Purchase Invoice")
		billed = (
			frappe.qb.from_(pii)
			.join(pi)
			.on(pii.parent == pi.name)
			.select(pii.base_net_amount)
			.where((pii.po_detail.isin([o.name for o in ordered])) & (pi.docstatus == 1))
		).run(as_dict=True)
		if billed:
			return sum(flt(b.base_net_amount) for b in billed), ordered[0].supplier
		return sum(flt(o.base_net_amount) for o in ordered), ordered[0].supplier
	return sum(flt(l.amount) or flt(l.qty) * flt(l.rate) for l in lines), None


@as_system
def make_disposal_service_request(disposal, service_item, schedule_date=None):
	"""Draft purchase request for disposing of the items on a PPE Disposal."""
	schedule_date = max(getdate(schedule_date or disposal.disposal_date or nowdate()), getdate(nowdate()))
	mr = frappe.new_doc("Material Request")
	mr.material_request_type = "Purchase"
	mr.company = disposal.company
	mr.transaction_date = nowdate()
	mr.schedule_date = schedule_date
	weight = f", {flt(disposal.total_weight):g} kg" if flt(disposal.total_weight) else ""
	mr.append(
		"items",
		{
			"item_code": service_item,
			"qty": 1,
			"schedule_date": schedule_date,
			"description": _("{0} of {1} PPE items{2} ({3})").format(
				_(disposal.disposal_method or "Disposal"), f"{flt(disposal.total_qty):g}", weight, disposal.name
			),
			"cost_center": get_default_cost_center(disposal.company),
			"ppe_document_type": disposal.doctype,
			"ppe_document": disposal.name,
		},
	)
	mr.flags.ignore_permissions = True
	mr.insert()
	stamp_owner(mr)
	return mr.name


def make_shortage_request(issue_mr, submit=True, values=None):
	needed = {}
	for d in issue_mr.items:
		key = (d.item_code, d.warehouse)
		needed[key] = needed.get(key, 0) + flt(d.stock_qty or d.qty)

	shortages = []
	for (item_code, warehouse), qty in needed.items():
		actual = flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty"))
		if qty > actual:
			shortages.append((item_code, warehouse, qty - max(actual, 0)))
	if not shortages:
		return None

	pr = frappe.new_doc("Material Request")
	pr.material_request_type = "Purchase"
	pr.company = issue_mr.company
	pr.transaction_date = nowdate()
	pr.schedule_date = add_days(nowdate(), 7)
	for item_code, warehouse, qty in shortages:
		pr.append(
			"items",
			{
				"item_code": item_code,
				"qty": qty,
				"warehouse": warehouse,
				"schedule_date": pr.schedule_date,
				"description": _("PPE shortfall for {0}").format(issue_mr.name),
			},
		)
	insert_request(pr, values)
	if submit:
		pr.submit()
	add_comment(pr, _("Raised automatically for the PPE shortfall on {0}").format(get_link_to_form("Material Request", issue_mr.name)))
	return pr.name


@frappe.whitelist()
def make_ppe_issue(source_name, target_doc=None):
	"""Material Request -> Stock Entry of type PPE Issue."""
	from erpnext.stock.doctype.material_request.material_request import make_stock_entry

	se = make_stock_entry(source_name, target_doc)
	se.stock_entry_type = "PPE Issue"
	set_ppe_accounts(se)
	return se


# ── Stock Entries created by PPE documents ───────────────────────────────────


@as_system
def submit_request(name):
	"""Submit a drafted PPE Material Request (Item permission is checked on submit)."""
	mr = frappe.get_doc("Material Request", name)
	if mr.docstatus == 0:
		mr.flags.ignore_permissions = True
		mr.submit()
	return mr.name


@as_system
def make_stock_entry(stock_entry_type, company, rows, reference, posting_date=None, submit=True, remarks=None):
	"""Create (and submit) a PPE stock entry.

	`rows` are dicts with item_code, qty and s_warehouse/t_warehouse, plus any of
	employee, ppe_assignment, ppe_assignment_item, basic_rate, allow_zero_valuation_rate.
	`reference` is the PPE document that owns the entry; it alone may cancel it.
	"""
	se = frappe.new_doc("Stock Entry")
	se.stock_entry_type = stock_entry_type
	se.purpose = PPE_STOCK_ENTRY_TYPES[stock_entry_type]
	se.company = company
	se.posting_date = posting_date or nowdate()
	se.set_posting_time = 1 if posting_date else 0
	se.remarks = remarks or _("{0} for {1} {2}").format(stock_entry_type, _(reference.doctype), reference.name)
	dimensions = dimension_values(reference)
	for r in rows:
		se.append("items", {**dimensions, "ppe_document_type": reference.doctype, "ppe_document": reference.name, **dict(r)})
	set_ppe_accounts(se)
	se.flags.ignore_permissions = True
	se.flags.from_ppe_document = True
	se.insert()
	stamp_owner(se)
	if submit:
		se.submit()
	return se


# Documents a PPE document leaves alone when it is cancelled: they are shared, downstream or
# history, and must not stop the cancel (Frappe's linked-document check and its Cancel All)
CANCEL_IGNORED = (
	"PPE Audit Log",
	"Stock Entry",  # its own entries are undone in before_cancel; others only reference it
	"Material Request",  # may be consolidated or already ordered; procurement owns it
	"Additional Salary",  # recovery is released in before_cancel
	"Journal Entry",
	"Payment Entry",
	"Full and Final Statement",
)


def owned_entries(reference, docstatus=1):
	"""Stock Entries a PPE document posted (its name is on their lines as PPE Document)."""
	return frappe.get_all(
		"Stock Entry Detail",
		filters={"ppe_document_type": reference.doctype, "ppe_document": reference.name, "docstatus": docstatus, "parenttype": "Stock Entry"},
		pluck="parent",
		distinct=True,
	)


def reverse_owned_entries(reference):
	"""Cancelling a PPE document: cancel the stock entries it posted and put the holdings they
	moved back as they were; delete its drafts. Only items already disposed of stop it."""
	for name in owned_entries(reference, 0):
		frappe.delete_doc("Stock Entry", name, ignore_permissions=True, force=True)
	for name in owned_entries(reference, 1):
		se = frappe.get_doc("Stock Entry", name)
		if se.stock_entry_type in RETURN_OUTCOME_BY_TYPE:
			disposals = frappe.get_all(
				"PPE Disposal Item",
				filters={"collection_detail": ["in", [d.name for d in se.items]], "docstatus": 1},
				pluck="parent",
				distinct=True,
			)
			if disposals:
				frappe.throw(
					_("Items received back on {0} have already been disposed of on {1}. Cancel that disposal first.").format(
						get_link_to_form("Stock Entry", name),
						", ".join(get_link_to_form("PPE Disposal", d) for d in disposals),
					),
					title=_("Already Disposed"),
				)
		cancel_ppe_stock_entry(name)
		if se.stock_entry_type in RETURN_OUTCOME_BY_TYPE:
			undo_returns(se, reference)


def undo_returns(se, reference):
	"""The holdings a cancelled return / collection entry had received back are with the employee again."""
	for d in se.items:
		if not d.get("ppe_assignment_item"):
			continue
		h = get_holding(d.ppe_assignment_item)
		returned = max(flt(h.returned_qty) - flt(d.qty), 0)
		if h.holding_status in ("Returned", "Returned to Stock"):
			set_holding_status(
				h.name,
				status_before_return(h, reference),
				reference=reference,
				event=_("Return reversed"),
				remarks=_("{0} cancelled").format(se.name),
				values={"returned_qty": returned},
			)
		else:
			frappe.db.set_value("PPE Assignment Item", h.name, "returned_qty", returned, update_modified=False)
			from upande_ppe.ppe_management.serials import undo_returned_part

			undo_returned_part(h.name, reference)
		for new_row in frappe.get_all("PPE Assignment Item", filters={"replaces": h.name, "docstatus": 1}, pluck="name"):
			frappe.db.set_value("PPE Assignment Item", new_row, "old_item_returned", 0, update_modified=False)
		frappe.get_doc("PPE Assignment", h.parent).db_set_totals()


def status_before_return(h, reference):
	"""What the holding was before this document received it back: from the audit row the return
	itself wrote (later moves, such as a disposal cancelled since, do not count)."""
	from upande_ppe.ppe_management.utils import get_previous_holding_status

	row = frappe.get_all(
		"PPE Audit Log",
		filters={
			"ppe_assignment_item": h.name,
			"category": "Holding",
			"to_status": ["in", ["Returned", "Returned to Stock"]],
			"reference_doctype": reference.doctype,
			"reference_name": reference.name,
		},
		fields=["from_status"],
		order_by="name desc",
		limit=1,
	)
	return (row[0].from_status if row else None) or get_previous_holding_status(h.name, h.holding_status)


@as_system
def cancel_ppe_stock_entry(name):
	if not name or not frappe.db.exists("Stock Entry", name):
		return
	se = frappe.get_doc("Stock Entry", name)
	if se.docstatus != 1:
		return
	se.flags.ignore_permissions = True
	se.flags.from_ppe_document = True
	se.cancel()


PPE_DOCTYPES = (
	"PPE Audit Log",
	"PPE Assignment",
	"Bulk PPE Assignment",
	"PPE Inspection",
	"PPE Cleaning",
	"PPE Repair",
	"PPE Disposal",
	"PPE Exit Clearance",
)


def set_ppe_accounts(se):
	"""PPE moves post to the company's PPE Expense account and cost center."""
	if se.stock_entry_type not in PPE_STOCK_ENTRY_TYPES or not se.company:
		return
	defaults = get_company_defaults(se.company)
	cost_centers = {}
	for d in se.items:
		if defaults.get("ppe_expense_account") and se.stock_entry_type in ("PPE Issue", "PPE Return", "PPE Repair Materials"):
			d.expense_account = defaults.ppe_expense_account
		if not d.cost_center:
			# The employee's payroll cost center (else department's, else PPE Settings)
			key = d.get("employee")
			if key not in cost_centers:
				cost_centers[key] = get_cost_center(se.company, key)
			d.cost_center = cost_centers[key]
		if se.stock_entry_type in ("PPE Disposal Collection", "PPE Disposal"):
			# Expensed on issue; the disposal warehouse tracks quantity only
			d.allow_zero_valuation_rate = 1
			d.basic_rate = 0
			if se.stock_entry_type == "PPE Disposal Collection":
				d.set_basic_rate_manually = 1


# ── Stock Entry hooks ────────────────────────────────────────────────────────


def stock_entry_before_validate(doc, method=None):
	if doc.docstatus == 0:
		fill_ppe_fields_from_request(doc)
		if (
			doc.purpose == "Material Issue"
			and doc.stock_entry_type in (None, "", "Material Issue")
			and doc.items
			and all(d.get("ppe_assignment") for d in doc.items)
		):
			doc.stock_entry_type = "PPE Issue"
		set_ppe_accounts(doc)
		if doc.stock_entry_type == "PPE Issue":
			release_resized_lines(doc)


def release_resized_lines(doc):
	"""A line issued in another size than requested no longer matches its Material Request line,
	which ERPNext would refuse; the PPE assignment line still ties it to the request."""
	for d in doc.items:
		if not d.get("material_request_item"):
			continue
		requested = frappe.db.get_value("Material Request Item", d.material_request_item, "item_code")
		if requested and requested != d.item_code:
			d.material_request = None
			d.material_request_item = None


def fill_ppe_fields_from_request(doc):
	mr_items = [d.material_request_item for d in doc.items if d.get("material_request_item") and not d.get("ppe_assignment")]
	if not mr_items:
		return
	source = {
		r.name: r
		for r in frappe.get_all(
			"Material Request Item",
			filters={"name": ["in", mr_items]},
			fields=["name", "ppe_assignment", "ppe_assignment_item"],
		)
	}
	for d in doc.items:
		s = source.get(d.get("material_request_item"))
		if s and s.ppe_assignment:
			d.ppe_assignment = s.ppe_assignment
			d.ppe_assignment_item = s.ppe_assignment_item


def stock_entry_validate(doc, method=None):
	validate_ppe_route(doc)
	if doc.stock_entry_type == "PPE Issue":
		validate_issue_lines(doc)
		if doc.docstatus < 2:
			from upande_ppe.ppe_management.serials import validate_issue_serials

			validate_issue_serials(doc)
	elif doc.stock_entry_type in RETURN_OUTCOME_BY_TYPE and doc.docstatus < 2:
		from upande_ppe.ppe_management.serials import validate_unit_picks

		validate_unit_picks(doc)


def stock_entry_before_submit(doc, method=None):
	if doc.stock_entry_type == "PPE Issue":
		validate_acknowledgement_before_issue(doc)
		warn_old_items_not_returned(doc)
	for lines in user_return_lines(doc).values():
		seen = {}
		for d in lines:
			seen[d.ppe_assignment_item] = seen.get(d.ppe_assignment_item, 0) + flt(d.qty)
		for holding, qty in seen.items():
			check_returnable(get_holding(holding), qty)


def stock_entry_on_submit(doc, method=None):
	if doc.stock_entry_type == "PPE Issue":
		from upande_ppe.ppe_management.doctype.ppe_assignment.ppe_assignment import sync_issue

		sync_issue(doc)
	# Old PPE the store keeper confirmed was handed in
	for (doctype, name), lines in user_return_lines(doc).items():
		reference = frappe.get_doc(doctype, name)
		apply_returns(
			reference,
			doc,
			RETURN_OUTCOME_BY_TYPE[doc.stock_entry_type],
			[{"ppe_assignment_item": d.ppe_assignment_item, "qty": flt(d.qty)} for d in lines],
		)


def stock_entry_before_cancel(doc, method=None):
	owner = next((d for d in doc.items if d.get("ppe_document")), None)
	if owner and not doc.flags.from_ppe_document:
		frappe.throw(
			_("This Stock Entry was posted by {0}. Cancel {0} instead: that cancels this entry too and puts the PPE records back.").format(
				get_link_to_form(owner.ppe_document_type, owner.ppe_document)
			),
			title=_("Linked to a PPE Document"),
		)


def stock_entry_on_cancel(doc, method=None):
	# PPE documents keep a link to the entries they posted, as history; those links never stop
	# the entry being cancelled. Added here, after ERPNext's on_cancel has set its own list and
	# before Frappe checks the links.
	if doc.stock_entry_type in PPE_STOCK_ENTRY_TYPES or doc.flags.from_ppe_document:
		doc.ignore_linked_doctypes = (*(doc.get("ignore_linked_doctypes") or ()), *PPE_DOCTYPES)
	if doc.stock_entry_type == "PPE Issue":
		from upande_ppe.ppe_management.doctype.ppe_assignment.ppe_assignment import sync_issue

		sync_issue(doc, cancelled=True)


def validate_issue_lines(doc):
	missing = [str(d.idx) for d in doc.items if not d.get("ppe_assignment_item")]
	if missing:
		frappe.throw(
			_("PPE Issue lines must come from a PPE Assignment (rows {0}). Make the entry from the assignment's Material Request.").format(
				", ".join(missing)
			),
			title=_("Not a PPE Line"),
		)

	requested = {}
	for d in doc.items:
		requested[d.ppe_assignment_item] = requested.get(d.ppe_assignment_item, 0) + flt(d.transfer_qty or d.qty)

	for d in doc.items:
		row = frappe.db.get_value(
			"PPE Assignment Item", d.ppe_assignment_item, ["parent", "qty", "issued_qty", "item_code"], as_dict=True
		)
		if not row or row.parent != d.ppe_assignment:
			frappe.throw(_("Row {0}: the PPE assignment line no longer exists.").format(d.idx))
		parent = frappe.db.get_value(
			"PPE Assignment", row.parent, ["docstatus", "employee", "status", "is_opening", "on_hold", "manually_closed"], as_dict=True
		)
		if parent.docstatus != 1:
			frappe.throw(_("Row {0}: PPE Assignment {1} is not submitted.").format(d.idx, row.parent))
		if cint(parent.on_hold) or cint(parent.manually_closed):
			frappe.throw(
				_("Row {0}: PPE Assignment {1} is {2}; resume or re-open it before issuing.").format(d.idx, row.parent, _(parent.status)),
				title=_("Assignment {0}").format(_(parent.status)),
			)
		if parent.is_opening == "Yes":
			frappe.throw(
				_("Row {0}: PPE Assignment {1} is an opening entry; its PPE was issued before this system and is not issued again.").format(
					d.idx, row.parent
				),
				title=_("Opening Entry"),
			)
		if d.item_code != row.item_code and not (flt(row.issued_qty) == 0 and is_other_size(row.item_code, d.item_code)):
			frappe.throw(
				_("Row {0}: item must be {1}, as on the PPE Assignment, or another size of it.").format(
					d.idx, frappe.bold(row.item_code)
				)
			)
		if d.get("employee") and d.employee != parent.employee:
			frappe.throw(_("Row {0}: this line belongs to employee {1}.").format(d.idx, parent.employee))
		d.employee = parent.employee
		validate_after_joining(parent.employee, doc.posting_date, "Issue posting date", _("Row {0}").format(d.idx))

		# issued_qty only counts submitted entries, and this one is synced after validate
		already = flt(row.issued_qty)
		if requested[d.ppe_assignment_item] > flt(row.qty) - already + 0.0001:
			frappe.throw(
				_("Row {0}: only {1} of {2} is still to be issued on {3}.").format(
					d.idx, flt(row.qty) - already, frappe.bold(row.item_code), row.parent
				),
				title=_("Over-issue"),
			)


def validate_acknowledgement_before_issue(doc):
	if get_settings().acknowledgement_timing != "Before Issue":
		return
	biometric = is_enabled("enable_biometric_acknowledgement") and doc.get("biometric_status") == "Verified"
	pending = []
	for name in {d.ppe_assignment for d in doc.items}:
		a = frappe.db.get_value("PPE Assignment", name, ["employee", "employee_name", "acknowledgement_status"], as_dict=True)
		if a.acknowledgement_status == "Acknowledged":
			continue
		if biometric and doc.get("bio_employee") == a.employee:
			continue  # the verification punch is itself the acknowledgement
		pending.append(f"{name} ({a.employee_name})")
	if pending:
		frappe.throw(
			_("PPE must be acknowledged before issue. Record the acknowledgement on:") + "<br>" + "<br>".join(pending),
			title=_("Acknowledgement Pending"),
		)


def warn_old_items_not_returned(doc):
	"""Safety first: never block the new PPE, but tell the store keeper what to collect.
	With a disposal warehouse, the draft collection that opens after the issue covers this."""
	if get_company_defaults(doc.company).get("disposal_warehouse"):
		return
	outstanding = []
	for d in doc.items:
		row = frappe.db.get_value(
			"PPE Assignment Item", d.ppe_assignment_item, ["replaces", "replacement_reason", "old_item_returned", "item_name"], as_dict=True
		)
		if row and row.replaces and not row.old_item_returned:
			reason = get_reason(row.replacement_reason) or {}
			if reason.get("requires_old_item_return"):
				outstanding.append(f"{row.item_name} ({row.replacement_reason})")
	if outstanding:
		frappe.msgprint(
			_("Collect the old item for:") + "<br>" + "<br>".join(outstanding) + "<br><br>"
			+ _("Use Create > Return of Old PPE on the assignment once it is handed in."),
			title=_("Old Items Not Yet Returned"),
			indicator="orange",
		)


# ── PPE route restriction ────────────────────────────────────────────────────

# Only issues: transfers between stores or branches (e.g. purchased stock moved on) stay free
ROUTED_PURPOSES = ("Material Issue",)


def validate_ppe_route(doc):
	"""With the restriction on, PPE is issued only through PPE documents."""
	settings = get_settings()
	if not cint(settings.restrict_ppe_items_to_ppe_route) or doc.flags.from_ppe_document:
		return
	if settings.ppe_route_bypass_role and settings.ppe_route_bypass_role in frappe.get_roles():
		return

	purpose = doc.get("purpose") if doc.doctype == "Stock Entry" else doc.get("material_request_type")
	if purpose not in ROUTED_PURPOSES:
		return
	# Entries posted by PPE documents carry from_ppe_document; a hand-made PPE Issue
	# passes only when every line comes from an assignment
	groups = set(get_ppe_item_groups())
	blocked = [
		f"{d.idx}: {d.item_code}"
		for d in doc.items
		if not d.get("ppe_assignment") and frappe.get_cached_value("Item", d.item_code, "item_group") in groups
	]
	if blocked:
		frappe.throw(
			_("PPE items can only be issued through a PPE Assignment, PPE Repair or PPE Disposal:")
			+ "<br>"
			+ "<br>".join(blocked),
			title=_("PPE Route Restricted"),
		)


def material_request_validate(doc, method=None):
	validate_ppe_route(doc)


# ── Returns and disposal collection (shared by replacements and exit clearance) ─

RETURNABLE_STATUSES = ("In Use", "In Cleaning", "In Repair", "Due for Replacement", "Expired", "Replaced", "Lost")


def holding_outstanding(h):
	"""What is still with the employee: issued less anything already returned."""
	return max(flt(h.issued_qty) - flt(h.get("returned_qty")), 0)


RETURN_ENTRY_TYPES = {"Return to Store": "PPE Return", "Send for Disposal": "PPE Disposal Collection"}
RETURN_OUTCOME_BY_TYPE = {v: k for k, v in RETURN_ENTRY_TYPES.items()}


def return_unit_rate(h, method, warehouse, posting_date=None):
	"""Value per unit of PPE received back into the store, by PPE Settings > PPE Return Rate."""
	method = method or "Zero"
	if method == "Remaining Value" and flt(h.issued_qty):
		from upande_ppe.ppe_management.utils import remaining_value

		return remaining_value(h.amount, h.issue_date, h.expiry_date, posting_date) / flt(h.issued_qty)
	if method == "Original Issue Rate":
		return flt(h.rate) or (flt(h.amount) / flt(h.issued_qty) if flt(h.issued_qty) else 0)
	valuation = flt(frappe.db.get_value("Bin", {"item_code": h.item_code, "warehouse": warehouse}, "valuation_rate")) or flt(
		frappe.get_cached_value("Item", h.item_code, "valuation_rate")
	)
	if method == "Current Valuation Rate":
		return valuation
	if method == "Last Purchase Rate":
		# An item never bought (e.g. stock brought in by receipt) has no purchase price: use its valuation
		return flt(frappe.get_cached_value("Item", h.item_code, "last_purchase_rate")) or valuation
	return 0.0


def return_line(company, outcome, r, return_rate="Zero", posting_date=None, defaults=None):
	"""One Stock Entry line receiving an employee's PPE back, to the store or for disposal.
	`r`: ppe_assignment_item, optional qty (default: all still with the employee), warehouse
	and ppe_inspection."""
	defaults = defaults or get_company_defaults(company)
	h = get_holding(r["ppe_assignment_item"])
	qty = flt(r.get("qty")) or holding_outstanding(h)
	check_returnable(h, qty)
	rate = 0.0
	if outcome == "Return to Store":
		# back to the store it was issued from, unless the person receiving chose another
		target = (
			r.get("warehouse")
			or h.get("warehouse")
			or frappe.db.get_value("PPE Assignment", h.parent, "issue_warehouse")
			or defaults.get("issue_warehouse")
		)
		if not target:
			frappe.throw(_("{0} on {1}: choose the warehouse it is received into.").format(h.item_name, h.parent))
	else:
		target = r.get("warehouse") or defaults.get("disposal_warehouse")
		if not target:
			get_company_defaults(company, ["disposal_warehouse"])  # names the missing setting
	if outcome == "Return to Store":
		rate = return_unit_rate(h, return_rate, target, posting_date)
	if frappe.get_cached_value("Warehouse", target, "company") != company:
		frappe.throw(_("Warehouse {0} belongs to another company.").format(target))
	return {
		"item_code": h.item_code,
		"qty": qty,
		"t_warehouse": target,
		"basic_rate": rate,
		# Our rate, never the warehouse's valuation (Zero means zero)
		"set_basic_rate_manually": 1,
		"allow_zero_valuation_rate": 0 if rate else 1,
		"employee": h.employee,
		"ppe_assignment": h.parent,
		"ppe_assignment_item": h.name,
		"ppe_inspection": r.get("ppe_inspection"),
		"ppe_serial_nos": r.get("serial_nos"),
	}


def receive_returned_items(reference, company, rows, return_rate="Zero", posting_date=None):
	"""Post the stock side of returned PPE and move each holding.

	`rows` are dicts: ppe_assignment_item, outcome ("Return to Store" |
	"Send for Disposal"), qty, remarks, optional ppe_inspection and warehouse.
	`qty` defaults to everything still with the employee; less is a partial return,
	which keeps the holding open with the rest.
	Returns {"Return to Store": se_name, "Send for Disposal": se_name}.
	"""
	defaults = get_company_defaults(company)
	out = {}
	for outcome, se_type in RETURN_ENTRY_TYPES.items():
		batch = [r for r in rows if r["outcome"] == outcome]
		if not batch:
			continue
		lines = []
		for r in batch:
			lines.append(return_line(company, outcome, r, return_rate, posting_date, defaults))
			r["qty"] = lines[-1]["qty"]
		se = make_stock_entry(se_type, company, lines, reference, posting_date=posting_date)
		out[outcome] = se.name
		apply_returns(reference, se, outcome, batch)
	return out


def new_return_entry(outcome, lines, return_rate="Zero"):
	"""A draft PPE Return / PPE Disposal Collection, opened for the store keeper to check
	against what was actually handed in: they delete or lower what was not, then submit.
	The holdings move only on submit. Returns its name; an existing draft for the same old
	items is reused rather than duplicated.
	`lines` are dicts: reference (the PPE document), ppe_assignment_item, optional ppe_inspection."""
	existing = draft_returns([l["ppe_assignment_item"] for l in lines])
	if existing:
		return existing[0]
	frappe.has_permission("Stock Entry", "create", throw=True)
	company = lines[0]["reference"].company
	defaults = get_company_defaults(company)
	se = frappe.new_doc("Stock Entry")
	se.stock_entry_type = RETURN_ENTRY_TYPES[outcome]
	se.purpose = PPE_STOCK_ENTRY_TYPES[se.stock_entry_type]
	se.company = company
	se.remarks = _("Old PPE handed in on replacement")
	for l in lines:
		reference = l["reference"]
		se.append(
			"items",
			{
				**dimension_values(reference),
				**return_line(company, outcome, l, return_rate, None, defaults),
				"ppe_document_type": reference.doctype,
				"ppe_document": reference.name,
			},
		)
	for d in se.items:
		# What ERPNext fills when a row is picked on the form; needed to save
		d.stock_uom = d.uom = frappe.get_cached_value("Item", d.item_code, "stock_uom")
		d.conversion_factor = 1
		d.transfer_qty = d.qty
		d.item_name = frappe.get_cached_value("Item", d.item_code, "item_name")
	set_ppe_accounts(se)
	se.insert()
	return se.name


def draft_returns(holdings):
	"""Draft PPE Return / Disposal Collection entries that already hold these old items."""
	if not holdings:
		return []
	return frappe.db.sql_list(
		"""select distinct se.name from `tabStock Entry` se
		join `tabStock Entry Detail` sed on sed.parent = se.name
		where se.docstatus = 0 and se.stock_entry_type in %(types)s
		and sed.ppe_assignment_item in %(holdings)s
		order by se.creation""",
		{"types": tuple(RETURN_ENTRY_TYPES.values()), "holdings": list(holdings)},
	)


def check_returnable(h, qty):
	if h.holding_status not in RETURNABLE_STATUSES:
		frappe.throw(
			_("{0} on {1} is already {2} and cannot be received back.").format(
				h.item_name, h.parent, frappe.bold(_(h.holding_status))
			)
		)
	outstanding = holding_outstanding(h)
	if flt(qty) <= 0 or flt(qty) > outstanding:
		frappe.throw(
			_("{0} on {1}: return between 1 and {2}, what is still with the employee.").format(
				h.item_name, h.parent, frappe.format(outstanding, {"fieldtype": "Float"})
			)
		)


def user_return_lines(doc):
	"""A PPE Return / Disposal Collection the store keeper checked and is submitting (opened from
	Return of Old PPE or after a replacement issue): its PPE lines, by PPE document."""
	if doc.stock_entry_type not in RETURN_OUTCOME_BY_TYPE or doc.flags.from_ppe_document:
		return {}
	out = {}
	for d in doc.items:
		if d.get("ppe_document") and d.get("ppe_assignment_item"):
			out.setdefault((d.ppe_document_type, d.ppe_document), []).append(d)
	return out


def apply_returns(reference, se, outcome, batch):
	"""Move each holding once its return / disposal collection entry is submitted."""
	_apply_returns(reference, se, outcome, batch)
	# % Returned on the assignments the items came from
	for parent in {get_holding(r["ppe_assignment_item"]).parent for r in batch}:
		frappe.get_doc("PPE Assignment", parent).db_set_totals()


def _apply_returns(reference, se, outcome, batch):
	from upande_ppe.ppe_management.serials import move_returned_part, parse, picking

	# The units each line names (filled in, or checked, when the entry was validated)
	named = {}
	for d in se.items:
		if d.get("ppe_assignment_item"):
			named.setdefault(d.ppe_assignment_item, []).extend(parse(d.get("ppe_serial_nos")))
	for r in batch:
		h = get_holding(r["ppe_assignment_item"])
		returned = flt(h.returned_qty) + flt(r["qty"])
		closed_as = "Returned to Stock" if outcome == "Return to Store" else "Returned"
		if returned < flt(h.issued_qty):
			move_returned_part(
				h.name,
				closed_as,
				reference,
				named.get(h.name),
				_("Returned to store") if outcome == "Return to Store" else _("Collected for disposal"),
				r.get("remarks"),
			)
			# Part back: the rest stays with the employee, the holding stays open
			frappe.db.set_value("PPE Assignment Item", h.name, "returned_qty", returned, update_modified=False)
			log_event(
				_("Partly returned to store") if outcome == "Return to Store" else _("Partly collected for disposal"),
				"Holding",
				reference=reference,
				holding=h,
				qty=r["qty"],
				remarks=" ".join(
					filter(
						None,
						[
							_("{0} of {1} back").format(
								frappe.format(returned, {"fieldtype": "Float"}), frappe.format(h.issued_qty, {"fieldtype": "Float"})
							),
							r.get("remarks"),
						],
					)
				),
			)
			continue
		with picking({h.name: named.get(h.name)}):
			set_holding_status(
				r["ppe_assignment_item"],
				closed_as,
				reference=reference,
				event=_("Returned to store") if outcome == "Return to Store" else _("Collected for disposal"),
				remarks=r.get("remarks"),
				values={"returned_qty": returned},
			)
		# The replacement line(s) for this item now show the old one as collected
		for new_row in frappe.get_all(
			"PPE Assignment Item", filters={"replaces": h.name, "docstatus": 1}, pluck="name"
		):
			frappe.db.set_value("PPE Assignment Item", new_row, "old_item_returned", 1, update_modified=False)
		log_event(
			_("{0} posted").format(se.stock_entry_type),
			"Stock",
			reference=se,
			holding=get_holding(r["ppe_assignment_item"]),
			remarks=_("For {0} {1}").format(_(reference.doctype), reference.name),
		)
