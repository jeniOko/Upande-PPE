# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, get_link_to_form

from upande_ppe.ppe_management.stock import cancel_ppe_stock_entry, make_stock_entry
from upande_ppe.ppe_management.utils import (
	clear_for_amendment,
	get_company_defaults,
	log_event,
	set_holding_status,
)


class PPEDisposal(Document):
	def insert(self, *args, **kwargs):
		# Before Frappe validates links, so an amendment never carries the cancelled original's requests
		clear_for_amendment(self)
		return super().insert(*args, **kwargs)

	def validate(self):
		self.set_default_warehouse()
		self.validate_warehouses()
		self.validate_items()
		self.total_qty = sum(flt(d.qty) for d in self.items)
		if self.docstatus == 0:
			self.status = "Draft"

	def before_submit(self):
		self.follow_procurement()
		if not self.disposer:
			frappe.throw(
				_("Set the Disposer before submitting: the licensed company the PPE is handed to. If procurement is buying the service, submit its Purchase Order first and the supplier is filled in."),
				title=_("Disposer Needed"),
			)

	def follow_procurement(self):
		"""Disposer and cost from the service request's Purchase Order and Invoice, as they come in."""
		if not self.service_request or frappe.db.get_value("Material Request", self.service_request, "docstatus") != 1:
			return False
		from upande_ppe.ppe_management.stock import request_lines_cost

		cost, supplier = request_lines_cost({"parent": self.service_request})
		changed = False
		if supplier and not self.disposer:
			self.disposer, changed = supplier, True
		if cost is not None and flt(cost) != flt(self.disposal_cost):
			self.disposal_cost, changed = cost, True
		return changed

	def on_submit(self):
		rows = [
			{
				"item_code": d.item_code,
				"qty": d.qty,
				"s_warehouse": d.warehouse,
				"employee": d.employee,
				"ppe_assignment": d.ppe_assignment,
				"ppe_assignment_item": d.ppe_assignment_item,
				"ppe_inspection": d.ppe_inspection,
			}
			for d in self.items
		]
		se = make_stock_entry(
			"PPE Disposal",
			self.company,
			rows,
			self,
			posting_date=self.disposal_date,
			remarks=_("Handed to {0} for {1}").format(self.disposer, _(self.disposal_method)),
		)
		self.db_set({"stock_entry": se.name, "status": "Disposed"})
		remarks = _("{0} by {1}").format(_(self.disposal_method), self.disposer)
		for d in self.items:
			if d.ppe_assignment_item:
				set_holding_status(d.ppe_assignment_item, "Disposed", reference=self, event=_("Disposed"), remarks=remarks)
		log_event(_("PPE disposed"), "Stock", reference=self, qty=self.total_qty, remarks=remarks)

	def before_cancel(self):
		# The disposal's own stock entry links back here; it is cancelled in on_cancel
		from upande_ppe.ppe_management.stock import CANCEL_IGNORED

		self.ignore_linked_doctypes = (*CANCEL_IGNORED, "Purchase Order", "Purchase Receipt", "Purchase Invoice")

	def on_cancel(self):
		cancel_ppe_stock_entry(self.stock_entry)
		for d in self.items:
			if d.ppe_assignment_item:
				set_holding_status(d.ppe_assignment_item, "Returned", reference=self, event=_("Disposal reversed"))
		self.db_set("status", "Cancelled")
		log_event(_("Disposal cancelled"), "Stock", reference=self, qty=self.total_qty)

	def on_update_after_submit(self):
		before = self.get_doc_before_save()
		if before and before.disposal_certificate != self.disposal_certificate and self.disposal_certificate:
			log_event(_("Disposal certificate attached"), "Stock", reference=self, remarks=self.disposal_certificate)

	def set_default_warehouse(self):
		if self.disposal_warehouses or not self.company:
			return
		warehouse = get_company_defaults(self.company).get("disposal_warehouse")
		if warehouse:
			self.append("disposal_warehouses", {"warehouse": warehouse})

	def validate_warehouses(self):
		for d in self.disposal_warehouses:
			if frappe.get_cached_value("Warehouse", d.warehouse, "company") != self.company:
				frappe.throw(_("Warehouse {0} belongs to another company.").format(d.warehouse))

	def validate_items(self):
		warehouses = {d.warehouse for d in self.disposal_warehouses}
		seen = set()
		for d in self.items:
			if not d.collection_detail:
				frappe.throw(_("Row {0}: use Get Items so every line traces to its collection.").format(d.idx))
			if d.collection_detail in seen:
				frappe.throw(_("Row {0}: this collection line is listed twice.").format(d.idx))
			seen.add(d.collection_detail)
			if d.warehouse not in warehouses:
				frappe.throw(_("Row {0}: warehouse {1} is not one of the chosen disposal warehouses.").format(d.idx, d.warehouse))
			other = disposed_in(d.collection_detail, exclude=self.name)
			if other:
				frappe.throw(
					_("Row {0}: {1} was already disposed on {2}.").format(
						d.idx, d.item_code, get_link_to_form("PPE Disposal", other)
					)
				)

	@frappe.whitelist()
	def get_items(self):
		self.check_permission("write")
		self.set_default_warehouse()
		warehouses = [d.warehouse for d in self.disposal_warehouses]
		if not warehouses:
			frappe.throw(_("Pick at least one disposal warehouse."))
		rows = frappe.db.sql(
			"""select sed.name as collection_detail, se.name as collection_stock_entry,
				sed.item_code, sed.item_name, sed.transfer_qty as qty, sed.t_warehouse as warehouse,
				sed.employee, sed.ppe_assignment, sed.ppe_assignment_item, sed.ppe_inspection
			from `tabStock Entry Detail` sed
			join `tabStock Entry` se on se.name = sed.parent
			where se.docstatus = 1 and se.stock_entry_type = 'PPE Disposal Collection'
				and se.company = %(company)s and sed.t_warehouse in %(warehouses)s
				and not exists (
					select 1 from `tabPPE Disposal Item` di
					where di.collection_detail = sed.name and di.docstatus = 1)
			order by se.posting_date, se.name, sed.idx""",
			{"company": self.company, "warehouses": warehouses},
			as_dict=True,
		)
		self.set("items", [])
		for r in rows:
			self.append("items", r)
		self.total_qty = sum(flt(d.qty) for d in self.items)
		if not rows:
			frappe.msgprint(_("Nothing is waiting for disposal in the chosen warehouses."), indicator="blue")


def disposed_in(collection_detail, exclude=None):
	return frappe.db.get_value(
		"PPE Disposal Item",
		{"collection_detail": collection_detail, "docstatus": 1, "parent": ["!=", exclude or ""]},
		"parent",
	)


@frappe.whitelist()
def get_default_disposal_warehouse(company):
	frappe.has_permission("PPE Disposal", "read", throw=True)
	return get_company_defaults(company).get("disposal_warehouse")


@frappe.whitelist()
def make_service_request(name, schedule_date=None):
	"""One draft purchase request for the disposal service, for procurement to take through
	RFQ, Purchase Order, Purchase Receipt and Purchase Invoice."""
	from upande_ppe.ppe_management.stock import make_disposal_service_request

	doc = frappe.get_doc("PPE Disposal", name)
	doc.check_permission("write")
	frappe.has_permission("Material Request", "create", throw=True)
	if doc.docstatus == 2:
		frappe.throw(_("The disposal is cancelled."))
	if doc.service_request and frappe.db.get_value("Material Request", doc.service_request, "docstatus") in (0, 1):
		frappe.throw(_("The disposal service is already on {0}.").format(get_link_to_form("Material Request", doc.service_request)))
	service_item = frappe.db.get_single_value("PPE Settings", "disposal_service_item")
	if not service_item:
		frappe.throw(
			_("Set the Disposal Service Item in PPE Settings > Cleaning & Repair first."), title=_("Disposal Service Item Needed")
		)
	mr = make_disposal_service_request(doc, service_item, schedule_date)
	doc.db_set("service_request", mr)
	log_event(_("Disposal service requested"), "Stock", reference=doc, remarks=mr)
	return mr


def follow_purchase(doc, method=None):
	"""Purchase Order / Invoice hooks: bring the supplier and cost back to the PPE Disposals they serve."""
	orders = {doc.name} if doc.doctype == "Purchase Order" else {d.purchase_order for d in doc.items if d.get("purchase_order")}
	requests = set(
		frappe.get_all("Purchase Order Item", filters={"parent": ["in", list(orders) or [""]]}, pluck="material_request")
	) - {None, ""}
	for name in frappe.get_all("PPE Disposal", filters={"service_request": ["in", list(requests) or [""]], "docstatus": ["<", 2]}, pluck="name"):
		disposal = frappe.get_doc("PPE Disposal", name)
		if disposal.follow_procurement():
			disposal.db_set({"disposer": disposal.disposer, "disposal_cost": disposal.disposal_cost})
			log_event(
				_("Disposal service updated from {0}").format(doc.doctype),
				"Stock",
				reference=disposal,
				amount=disposal.disposal_cost,
				remarks=" · ".join(filter(None, [doc.name, disposal.disposer])),
			)
