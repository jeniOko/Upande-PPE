# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""PPE Purchase Plan: what PPE will be needed up to a date, against what the stores have.

Need comes from five places, each switched on the form:
  Expiring          holdings that expire by the Plan Up To date, or are already due for replacement
  Inspection        planned checks due by then, times the share of past checks of the item found unfit
  Hiring            kits for people being hired: Employee Onboarding, Job Offer, Job Opening,
                    Job Requisition, each person counted once (the most advanced record wins)
  Open Request      PPE Assignments drafted, awaiting approval or approved but not yet issued
  Disposable Usage  average monthly issue of disposable PPE, carried forward to the date

Store plans compare each store's need with its own stock; Company plans add both up across the
company's stores (disposal stores left out) and buy into one receiving store. Available is
In stock + On order + Requested, as ERPNext's Bin keeps them. A sized item needed for new hires
is split across its sizes by the sizes issued before; with no history it is shown, not requested.
"""

import math
from collections import defaultdict

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_months, cint, date_diff, flt, get_link_to_form, getdate, nowdate

from upande_ppe.ppe_management.utils import ACTIVE_HOLDING_STATUSES, get_company_defaults, get_ppe_item_groups

MIN_INSPECTIONS = 5  # fewer past checks than this and the plan's Default Unfit Rate is used
DAYS_PER_MONTH = 30.44
DEMAND_FIELDS = {
	"Expiring": "expiring_qty",
	"Inspection": "inspection_qty",
	"Hiring": "hiring_qty",
	"Open Request": "open_request_qty",
	"Disposable Usage": "disposable_qty",
}
OPEN_REQUEST_STATUSES = ("Approved", "Partly Issued")
ROUND = 2


class PPEPurchasePlan(Document):
	def validate(self):
		if not self.plan_date and self.company:
			self.plan_date = add_months(self.posting_date or nowdate(), planning_months(self.company))
		self.set_defaults()
		if getdate(self.plan_date) < getdate(self.posting_date):
			frappe.throw(_("Plan Up To cannot be before the Posting Date."))
		if self.plan_by == "Company":
			self.warehouse = None
		if self.is_new() and not self.items:
			self.calculate()
		self.set_totals()
		self.status = "Draft"

	def onload(self):
		if self.docstatus == 1:
			self.refresh_progress()  # catches a request stopped or re-opened since

	def refresh_progress(self):
		"""Status, % Ordered and % Received from the Purchase Material Request."""
		values = progress_of(self.material_request)
		if any(self.get(k) != v for k, v in values.items()):
			self.db_set(values, update_modified=False)

	def before_submit(self):
		if not any(flt(d.purchase_qty) > 0 for d in self.items):
			frappe.throw(_("Nothing to buy: every Qty to Buy is zero. Use Calculate, or change the dates or what to plan for."))
		self.status = "Planned"

	def on_cancel(self):
		open_mr = self.material_request and frappe.db.get_value("Material Request", self.material_request, "docstatus")
		if open_mr in (0, 1):
			frappe.throw(
				_("Cancel or delete {0} first.").format(get_link_to_form("Material Request", self.material_request)),
				title=_("Purchase Request Raised"),
			)
		self.db_set({"status": "Cancelled"})

	def set_defaults(self):
		defaults = get_company_defaults(self.company) if self.company else frappe._dict()
		self.plan_by = self.plan_by or "Store"
		if self.plan_by == "Company" and not self.receiving_warehouse:
			self.receiving_warehouse = defaults.get("issue_warehouse")
		if self.plan_by == "Store" and not self.hiring_warehouse:
			self.hiring_warehouse = self.warehouse or defaults.get("issue_warehouse")
		self.schedule_date = self.schedule_date or self.posting_date
		self.usage_months = cint(self.usage_months) or 3

	def set_totals(self):
		self.total_demand = sum(flt(d.total_demand) for d in self.items)
		self.total_shortfall = sum(flt(d.shortfall_qty) for d in self.items)
		self.total_purchase_qty = sum(flt(d.purchase_qty) for d in self.items if not d.needs_size)

	# ── calculation ─────────────────────────────────────────────────────────

	@frappe.whitelist()
	def recalculate(self):
		"""Calculate on the form: refill the draft from today's data (the form then saves it)."""
		self.check_permission("create" if self.is_new() else "write")
		if self.docstatus != 0:
			frappe.throw(_("Only a draft plan can be recalculated."))
		self.calculate()

	def calculate(self):
		"""Refill Items and Sources from today's data. Qty to Buy starts at each shortfall."""
		self.set_defaults()
		self.store_fallback = get_company_defaults(self.company).get("issue_warehouse")
		self.needs = []  # source rows: dicts with source, item_code, warehouse, qty, ... and split
		counted = set()  # holdings already counted (expiring), so inspections do not count them again
		replacing = holdings_being_replaced(self.company)
		if self.include_expiring:
			counted |= self.add_expiring(replacing)
		if self.include_inspections:
			self.add_inspections(counted | replacing)
		if self.include_open_requests:
			self.add_open_requests()
		if self.include_hiring:
			self.add_hiring()
		if self.include_disposables:
			self.add_disposables()
		self.build_rows()
		self.set_totals()

	def store_of(self, warehouse):
		"""The store a need is planned in: its own (Store plans) or the receiving store (Company)."""
		if self.plan_by == "Company":
			return self.receiving_warehouse
		return warehouse or self.store_fallback

	def add_need(self, source, item_code, warehouse, qty, **ref):
		qty = flt(qty)
		if qty <= 0 or not item_code:
			return
		store = self.store_of(warehouse)
		if self.plan_by == "Store" and self.warehouse and store != self.warehouse:
			return
		self.needs.append(frappe._dict(source=source, item_code=item_code, warehouse=store, qty=qty, **ref))

	def add_expiring(self, replacing):
		counted = set()
		for h in active_holdings(self.company):
			if h.ppe_assignment_item in replacing:
				continue  # its replacement is an open request already
			due = h.holding_status in ("Due for Replacement", "Expired")
			expires = h.expiry_date and getdate(h.expiry_date) <= getdate(self.plan_date)
			if not (due or expires):
				continue
			counted.add(h.ppe_assignment_item)
			self.add_need(
				"Expiring",
				h.item_code,
				h.warehouse,
				h.qty,
				due_date=max(getdate(h.expiry_date or self.posting_date), getdate(self.posting_date)),
				reference_doctype="PPE Assignment",
				reference_name=h.ppe_assignment,
				employee=h.employee,
				employee_name=h.employee_name,
				remarks=_("Expires {0}").format(frappe.format(h.expiry_date, "Date")) if h.expiry_date else _(h.holding_status),
			)
		return counted

	def add_inspections(self, skip):
		holdings = {h.ppe_assignment_item: h for h in active_holdings(self.company)}
		rates = unfit_rates(self.company)
		default_rate = flt(self.default_unfit_rate) / 100
		for ins in planned_inspections(self.company, self.plan_date):
			h = holdings.get(ins.ppe_assignment_item)
			if not h or h.ppe_assignment_item in skip:
				continue
			family = frappe.get_cached_value("Item", h.item_code, "variant_of") or h.item_code
			unfit, checked = rates.get(family, (0, 0))
			rate = unfit / checked if checked >= MIN_INSPECTIONS else default_rate
			why = (
				_("{0}% of {1} past checks unfit").format(round(rate * 100), checked)
				if checked >= MIN_INSPECTIONS
				else _("Default rate {0}%").format(flt(self.default_unfit_rate))
			)
			self.add_need(
				"Inspection",
				h.item_code,
				h.warehouse,
				flt(h.qty) * rate,
				due_date=max(getdate(ins.scheduled_date), getdate(self.posting_date)),
				reference_doctype="PPE Inspection",
				reference_name=ins.name,
				employee=h.employee,
				employee_name=h.employee_name,
				remarks=why,
			)

	def add_open_requests(self):
		for d in open_request_lines(self.company):
			if d.disposable and self.include_disposables:
				continue  # already in the disposable usage average
			self.add_need(
				"Open Request",
				d.item_code,
				d.warehouse,
				d.pending,
				due_date=max(getdate(d.posting_date), getdate(self.posting_date)),
				reference_doctype="PPE Assignment",
				reference_name=d.parent,
				employee=d.employee,
				employee_name=d.employee_name or d.visitor_name,
				remarks=_(d.status) if d.docstatus else _("Draft"),
			)

	def add_hiring(self):
		hires = upcoming_hires(self.company, self.plan_date)
		if not hires:
			return
		if self.plan_by == "Store" and not self.hiring_warehouse:
			frappe.throw(
				_("Set the Store for New Hires (or a Default Issue Warehouse for {0} in PPE Settings) to plan their kits.").format(
					frappe.bold(self.company)
				)
			)
		for hire in hires:
			lines = kit_for_hire(hire, self.company)
			if not lines:
				continue
			kit = lines[0].get("kit")
			for line in lines:
				self.add_need(
					"Hiring",
					line["item_code"],
					self.hiring_warehouse,
					flt(line["qty"]) * hire.count,
					due_date=max(getdate(hire.due_date or self.posting_date), getdate(self.posting_date)),
					reference_doctype=hire.doctype,
					reference_name=hire.name,
					employee=hire.employee,
					employee_name=hire.who,
					remarks=_("{0} × {1}, kit {2}").format(hire.count, hire.designation or _("any role"), kit or "-"),
				)

	def add_disposables(self):
		months = cint(self.usage_months) or 3
		ahead = max(date_diff(self.plan_date, self.posting_date), 0) / DAYS_PER_MONTH
		if not ahead:
			return
		since = add_months(self.posting_date, -months)
		for d in disposable_usage(self.company, since, self.posting_date):
			self.add_need(
				"Disposable Usage",
				d.item_code,
				d.warehouse,
				flt(d.qty) / months * ahead,
				due_date=getdate(self.posting_date),
				remarks=_("{0} issued in the last {1} months").format(frappe.format(d.qty), months),
			)

	def build_rows(self):
		"""One line per item (and store). A sized template is split by its size history: the
		sizes share the whole-number total, so 5 boots stay 5, not 5 sizes each rounded up."""
		rows = {}
		self.set("sources", [])
		mixes = {}
		split_totals = defaultdict(float)  # (template, store): qty to share out across sizes

		def row_for(item_code, warehouse, needs_size=False):
			return rows.setdefault(
				(item_code, warehouse),
				frappe._dict(
					item_code=item_code,
					warehouse=warehouse,
					needs_size=needs_size,
					split_part=0.0,  # this row's fractional share of split templates
					split_qty=0,  # whole units it gets of them
					**{f: 0 for f in DEMAND_FIELDS.values()},
				),
			)

		for need in sorted(self.needs, key=lambda n: (n.source, str(n.due_date or ""), n.item_code)):
			field = DEMAND_FIELDS[need.source]
			if frappe.get_cached_value("Item", need.item_code, "has_variants"):
				if need.item_code not in mixes:
					mixes[need.item_code] = size_mix(need.item_code, self.company)
				if mixes[need.item_code]:
					split_totals[(need.item_code, need.warehouse)] += need.qty
					for variant, share in mixes[need.item_code]:
						row = row_for(variant, need.warehouse)
						row[field] += need.qty * share
						row.split_part += need.qty * share
					need.remarks = " · ".join(filter(None, [need.remarks, _("split by sizes issued before")]))
				else:
					row_for(need.item_code, need.warehouse, needs_size=True)[field] += need.qty
			else:
				row_for(need.item_code, need.warehouse)[field] += need.qty
			self.append("sources", {**need, "qty": round(need.qty, ROUND)})

		for (template, warehouse), qty in split_totals.items():
			for variant, units in share_out(math.ceil(round(qty, ROUND)), mixes[template]):
				rows[(variant, warehouse)].split_qty += units

		supply = stock_levels(self.company, [r.item_code for r in rows.values()], self.plan_by, self.receiving_warehouse)
		margin = flt(self.safety_margin) / 100
		self.set("items", [])
		for (item_code, warehouse), row in sorted(rows.items(), key=lambda kv: (item_label_key(kv[0][0]), kv[0][1] or "")):
			direct = sum(row[f] for f in DEMAND_FIELDS.values()) - row.pop("split_part")
			total = math.ceil(round(direct, ROUND)) + row.pop("split_qty")
			for f in DEMAND_FIELDS.values():
				row[f] = round(row[f], ROUND)
			if not total:
				continue  # a size that got none of the split
			bin_ = supply.get(item_code if self.plan_by == "Company" else (item_code, warehouse), {})
			available = flt(bin_.get("actual_qty")) + flt(bin_.get("ordered_qty")) + flt(bin_.get("indented_qty"))
			safety = math.ceil(total * margin)
			shortfall = max(math.ceil(total + safety - available), 0)
			item = frappe.get_cached_value("Item", item_code, ["item_name", "stock_uom", "variant_of"], as_dict=True)
			self.append(
				"items",
				{
					**row,
					"item_name": item.item_name,
					"uom": item.stock_uom,
					"size": size_of(item_code) if item.variant_of else None,
					"total_demand": total,
					"actual_qty": flt(bin_.get("actual_qty")),
					"ordered_qty": flt(bin_.get("ordered_qty")),
					"requested_qty": flt(bin_.get("indented_qty")),
					"available_qty": available,
					"safety_qty": safety,
					"shortfall_qty": shortfall,
					"purchase_qty": shortfall,
				},
			)

def planning_months(company):
	"""PPE Settings > Company Defaults > Purchase Planning Months, else 3."""
	return cint(get_company_defaults(company).get("planning_months")) or 3


@frappe.whitelist()
def get_default_plan_date(company, posting_date=None):
	"""Plan Up To for a new plan: the company's planning months from the Posting Date."""
	frappe.has_permission("PPE Purchase Plan", "read", throw=True)
	return add_months(posting_date or nowdate(), planning_months(company))


# ── data ─────────────────────────────────────────────────────────────────────


def active_holdings(company):
	"""What employees hold now, of the PPE item groups, with the store it came from."""
	groups = get_ppe_item_groups()
	return frappe.db.sql(
		f"""
		select ai.name as ppe_assignment_item, pa.name as ppe_assignment, pa.employee, pa.employee_name,
			ai.item_code, coalesce(nullif(ai.warehouse, ''), pa.issue_warehouse) as warehouse,
			ai.issued_qty - ai.returned_qty as qty, ai.expiry_date, ai.holding_status
		from `tabPPE Assignment Item` ai
		join `tabPPE Assignment` pa on pa.name = ai.parent
		where pa.docstatus = 1 and pa.company = %(company)s
			and ai.issued_qty > ai.returned_qty and ai.disposable = 0
			and ai.holding_status in %(statuses)s
			{"and ai.item_group in %(groups)s" if groups else ""}
		""",
		{"company": company, "statuses": ACTIVE_HOLDING_STATUSES, "groups": groups or [""]},
		as_dict=True,
	)


def holdings_being_replaced(company):
	"""Holdings an open Replacement already covers; that request is the need."""
	return set(
		frappe.db.sql_list(
			"""
			select ai.replaces from `tabPPE Assignment Item` ai
			join `tabPPE Assignment` pa on pa.name = ai.parent
			where pa.company = %s and ifnull(ai.replaces, '') != '' and pa.docstatus < 2
				and pa.status not in ('Rejected', 'Closed', 'Cancelled')
			""",
			company,
		)
	)


def planned_inspections(company, plan_date):
	return frappe.get_all(
		"PPE Inspection",
		filters={
			"company": company,
			"docstatus": 0,
			"inspection_type": "Scheduled Check",
			"scheduled_date": ["<=", plan_date],
			"ppe_assignment_item": ["is", "set"],
		},
		fields=["name", "ppe_assignment_item", "scheduled_date"],
	)


def unfit_rates(company):
	"""{item family: (found unfit, checked)} from submitted inspections, both kinds."""
	out = defaultdict(lambda: [0, 0])
	scheduled = frappe.db.sql(
		"""
		select coalesce(nullif(i.variant_of, ''), pi.item_code) as family,
			sum(pi.outcome = 'Unfit – Replace') as unfit, count(*) as checked
		from `tabPPE Inspection` pi join `tabItem` i on i.name = pi.item_code
		where pi.docstatus = 1 and pi.company = %s and pi.inspection_type = 'Scheduled Check'
			and pi.outcome in ('Fit for Use', 'Fit – Monitor', 'Unfit – Replace')
		group by family
		""",
		company,
		as_dict=True,
	)
	standard = frappe.db.sql(
		"""
		select coalesce(nullif(i.variant_of, ''), h.item_code) as family,
			sum(h.action = 'Replace') as unfit, count(*) as checked
		from `tabPPE Inspection Holding` h
		join `tabPPE Inspection` pi on pi.name = h.parent
		join `tabItem` i on i.name = h.item_code
		where pi.docstatus = 1 and pi.company = %s and h.parenttype = 'PPE Inspection'
		group by family
		""",
		company,
		as_dict=True,
	)
	for r in scheduled + standard:
		out[r.family][0] += cint(r.unfit)
		out[r.family][1] += cint(r.checked)
	return {k: tuple(v) for k, v in out.items()}


def open_request_lines(company):
	return frappe.db.sql(
		"""
		select ai.item_code, coalesce(nullif(ai.warehouse, ''), pa.issue_warehouse) as warehouse,
			ai.qty - ai.issued_qty as pending, ai.disposable, pa.name as parent, pa.posting_date,
			pa.employee, pa.employee_name, pa.visitor_name, pa.status, pa.docstatus
		from `tabPPE Assignment Item` ai
		join `tabPPE Assignment` pa on pa.name = ai.parent
		where pa.company = %s and ai.qty > ai.issued_qty
			and ((pa.docstatus = 0 and pa.approval_status != 'Rejected')
				or (pa.docstatus = 1 and pa.status in %s))
		""",
		(company, OPEN_REQUEST_STATUSES),
		as_dict=True,
	)


def disposable_usage(company, since, until):
	return frappe.db.sql(
		"""
		select ai.item_code, coalesce(nullif(ai.warehouse, ''), pa.issue_warehouse) as warehouse,
			sum(ai.issued_qty) as qty
		from `tabPPE Assignment Item` ai
		join `tabPPE Assignment` pa on pa.name = ai.parent
		where pa.docstatus = 1 and pa.company = %s and ai.disposable = 1 and ai.issued_qty > 0
			and ai.issue_date between %s and %s
		group by ai.item_code, warehouse
		""",
		(company, since, until),
		as_dict=True,
	)


def stock_levels(company, item_codes, plan_by, receiving_warehouse=None):
	"""Bin quantities: by (item, store), or by item over the company's stores (Company plans)."""
	item_codes = list({i for i in item_codes if i})
	if not item_codes:
		return {}
	disposal = [d.disposal_warehouse for d in frappe.get_cached_doc("PPE Settings").company_defaults if d.disposal_warehouse]
	bins = frappe.db.sql(
		"""
		select b.item_code, b.warehouse, b.actual_qty, b.ordered_qty, b.indented_qty
		from `tabBin` b join `tabWarehouse` w on w.name = b.warehouse
		where w.company = %s and b.item_code in %s and b.warehouse not in %s
		""",
		(company, item_codes, disposal or [""]),
		as_dict=True,
	)
	out = {}
	for b in bins:
		key = b.item_code if plan_by == "Company" else (b.item_code, b.warehouse)
		total = out.setdefault(key, defaultdict(float))
		for f in ("actual_qty", "ordered_qty", "indented_qty"):
			total[f] += flt(b[f])
	return out


def size_mix(template, company):
	"""[(variant, share)] of a sized item, from what was issued before; [] with no history."""
	rows = frappe.db.sql(
		"""
		select ai.item_code, sum(ai.issued_qty) as qty
		from `tabPPE Assignment Item` ai
		join `tabPPE Assignment` pa on pa.name = ai.parent
		join `tabItem` i on i.name = ai.item_code
		where pa.docstatus = 1 and pa.company = %s and i.variant_of = %s and i.disabled = 0 and ai.issued_qty > 0
		group by ai.item_code
		""",
		(company, template),
		as_dict=True,
	)
	total = sum(flt(r.qty) for r in rows)
	return [(r.item_code, flt(r.qty) / total) for r in rows] if total else []


def share_out(units, mix):
	"""Whole `units` across [(variant, share)], largest remainders first: [(variant, units)]."""
	exact = [(variant, units * share) for variant, share in mix]
	given = {variant: math.floor(q) for variant, q in exact}
	left = units - sum(given.values())
	for variant, q in sorted(exact, key=lambda e: e[1] - math.floor(e[1]), reverse=True)[:left]:
		given[variant] += 1
	return list(given.items())


def size_of(item_code):
	from upande_ppe.ppe_management.sizes import size_label

	return size_label(item_code) or None


def item_label_key(item_code):
	return frappe.get_cached_value("Item", item_code, "item_name") or item_code


# ── hiring ───────────────────────────────────────────────────────────────────


def upcoming_hires(company, plan_date):
	"""People expected to join by `plan_date`, each once: an Onboarding hides its Job Offer and
	applicant; Offers and known applicants reduce their Job Opening's vacancies; Openings reduce
	their Job Requisition's positions. Rows: doctype, name, count, designation, department,
	employee, who, due_date."""
	if not frappe.db.exists("DocType", "Job Requisition"):
		return []  # HRMS not installed
	hires = []
	taken_applicants, taken_offers = set(), set()

	for ob in frappe.get_all(
		"Employee Onboarding",
		filters={"company": company, "docstatus": ["<", 2], "boarding_status": ["!=", "Completed"]},
		fields=["name", "job_applicant", "job_offer", "employee", "employee_name", "designation", "department", "date_of_joining"],
	):
		taken_applicants.add(ob.job_applicant)
		taken_offers.add(ob.job_offer)
		if ob.date_of_joining and getdate(ob.date_of_joining) > getdate(plan_date):
			continue
		if kitted(ob.employee, ob.name):
			continue  # the kit is already requested or issued
		hires.append(
			frappe._dict(
				doctype="Employee Onboarding",
				name=ob.name,
				count=1,
				designation=ob.designation,
				department=ob.department,
				employee=ob.employee,
				who=ob.employee_name or ob.job_applicant,
				due_date=ob.date_of_joining,
			)
		)

	hired = set(frappe.get_all("Employee", filters={"job_applicant": ["is", "set"]}, pluck="job_applicant"))
	for offer in frappe.get_all(
		"Job Offer",
		filters={"company": company, "docstatus": ["<", 2], "status": ["in", ["Accepted", "Awaiting Response"]]},
		fields=["name", "job_applicant", "applicant_name", "designation", "offer_date", "status"],
	):
		if offer.name in taken_offers or offer.job_applicant in taken_applicants or offer.job_applicant in hired:
			continue
		taken_applicants.add(offer.job_applicant)
		opening = frappe.db.get_value("Job Applicant", offer.job_applicant, "job_title")
		hires.append(
			frappe._dict(
				doctype="Job Offer",
				name=offer.name,
				count=1,
				designation=offer.designation,
				department=opening and frappe.db.get_value("Job Opening", opening, "department"),
				who=offer.applicant_name or offer.job_applicant,
				due_date=None,
			)
		)

	opening_vacancies = defaultdict(int)  # per requisition: vacancies its openings plan for
	for op in frappe.get_all(
		"Job Opening",
		filters={"company": company},
		fields=["name", "status", "planned_vacancies", "designation", "department", "job_requisition", "closes_on"],
	):
		vacancies = cint(op.planned_vacancies)
		if op.job_requisition:
			opening_vacancies[op.job_requisition] += vacancies or 1
		if op.status != "Open" or not vacancies:
			continue
		applicants = set(frappe.get_all("Job Applicant", filters={"job_title": op.name}, pluck="name"))
		filled = len(applicants & (taken_applicants | hired))
		remaining = vacancies - filled
		if remaining <= 0:
			continue
		hires.append(
			frappe._dict(
				doctype="Job Opening",
				name=op.name,
				count=remaining,
				designation=op.designation,
				department=op.department,
				who=_("{0} vacancies").format(remaining),
				due_date=op.closes_on,
			)
		)

	for req in frappe.get_all(
		"Job Requisition",
		filters={"company": company, "status": ["in", ["Pending", "Open & Approved"]]},
		fields=["name", "no_of_positions", "designation", "department", "expected_by"],
	):
		if req.expected_by and getdate(req.expected_by) > getdate(plan_date):
			continue
		remaining = cint(req.no_of_positions) - opening_vacancies.get(req.name, 0)
		if remaining <= 0:
			continue
		hires.append(
			frappe._dict(
				doctype="Job Requisition",
				name=req.name,
				count=remaining,
				designation=req.designation,
				department=req.department,
				who=_("{0} positions").format(remaining),
				due_date=req.expected_by,
			)
		)
	return hires


def kitted(employee, onboarding):
	"""An Initial Issue for this onboarding (or employee) is already raised or issued."""
	filters = {"docstatus": ["<", 2], "assignment_type": "Initial Issue"}
	if frappe.db.exists("PPE Assignment", {**filters, "employee_onboarding": onboarding}):
		return True
	return bool(employee and frappe.db.exists("PPE Assignment", {**filters, "employee": employee}))


def kit_for_hire(hire, company):
	"""Kit lines for a person being hired: the real employee when the onboarding has one (their
	sizes are known), else someone with the role and department, matched the same way."""
	from upande_ppe.ppe_management.doctype.ppe_kit.ppe_kit import get_kit_lines

	if hire.employee and frappe.db.exists("Employee", hire.employee):
		person = frappe.get_cached_doc("Employee", hire.employee)
	else:
		person = frappe._dict(name=None, designation=hire.designation, department=hire.department)
	kit, base, lines = get_kit_lines(person, company)
	for line in lines:
		line["kit"] = kit or base
	return lines


# ── actions ──────────────────────────────────────────────────────────────────


@frappe.whitelist()
def make_material_request(source_name, target_doc=None):
	"""Create > Purchase Material Request: an unsaved request for the Qty to Buy, opened for the
	user to check, fill in anything their setup requires, and save. Saving links it to the plan."""
	from frappe.model.mapper import get_mapped_doc

	plan = frappe.get_doc("PPE Purchase Plan", source_name)
	plan.check_permission("read")
	frappe.has_permission("Material Request", "create", throw=True)
	if plan.docstatus != 1:
		frappe.throw(_("Submit the plan first."))
	if plan.material_request and frappe.db.get_value("Material Request", plan.material_request, "docstatus") in (0, 1):
		frappe.throw(_("The purchase is already requested on {0}.").format(get_link_to_form("Material Request", plan.material_request)))
	missing = [str(d.idx) for d in plan.items if flt(d.purchase_qty) > 0 and not d.needs_size and not d.warehouse]
	if missing:
		frappe.throw(_("Rows {0} have no store. Amend the plan, set the stores and Calculate again.").format(", ".join(missing)))
	schedule_date = max(getdate(plan.schedule_date or plan.posting_date), getdate(nowdate()))

	def set_header(source, target):
		target.material_request_type = "Purchase"
		target.transaction_date = nowdate()
		target.schedule_date = schedule_date
		stores = {d.warehouse for d in target.items}
		target.set_warehouse = stores.pop() if len(stores) == 1 else None
		target.run_method("set_missing_values")

	def set_line(source, target, source_parent):
		target.qty = flt(source.purchase_qty)
		target.stock_qty = flt(source.purchase_qty)
		target.conversion_factor = 1
		target.schedule_date = schedule_date
		target.ppe_document_type = "PPE Purchase Plan"
		target.ppe_document = source_parent.name

	return get_mapped_doc(
		"PPE Purchase Plan",
		source_name,
		{
			"PPE Purchase Plan": {
				"doctype": "Material Request",
				"field_map": {"company": "company"},
				"field_no_map": ["status", "naming_series", "posting_date", "schedule_date", "material_request", "remarks"],
				"validation": {"docstatus": ["=", 1]},
			},
			"PPE Purchase Plan Item": {
				"doctype": "Material Request Item",
				"field_map": {"item_code": "item_code", "warehouse": "warehouse", "uom": "uom"},
				"field_no_map": ["material_request", "qty", "actual_qty", "ordered_qty"],
				"condition": lambda d: flt(d.purchase_qty) > 0 and not d.needs_size,
				"postprocess": set_line,
			},
		},
		target_doc,
		set_header,
	)


def progress_of(material_request):
	"""{status, per_ordered, per_received} of a submitted plan, from its request."""
	mr = material_request and frappe.db.get_value(
		"Material Request", material_request, ["docstatus", "status", "per_ordered", "per_received"], as_dict=True
	)
	if not mr or mr.docstatus == 2:
		return {"status": "Planned", "per_ordered": 0, "per_received": 0}
	ordered, received = flt(mr.per_ordered), flt(mr.per_received)
	if received >= 100:
		status = "Received"
	elif received > 0:
		status = "Partly Received"
	elif mr.status == "Stopped":
		status = "Stopped"
	elif ordered >= 100:
		status = "Ordered"
	elif ordered > 0:
		status = "Partly Ordered"
	else:
		status = "Requested"
	return {"status": status, "per_ordered": ordered, "per_received": received}


def refresh_plans(material_requests):
	for name in frappe.get_all(
		"PPE Purchase Plan", filters={"material_request": ["in", list(material_requests) or [""]], "docstatus": 1}, pluck="name"
	):
		frappe.get_doc("PPE Purchase Plan", name).refresh_progress()


def follow_purchase(doc, method=None):
	"""Purchase Order / Receipt / Invoice submitted or cancelled: move the plans whose request it serves."""
	requests = {d.get("material_request") for d in doc.items} - {None, ""}
	if doc.doctype != "Purchase Order":
		orders = {d.get("purchase_order") for d in doc.items} - {None, ""}
		if orders:
			requests |= set(
				frappe.get_all("Purchase Order Item", filters={"parent": ["in", list(orders)]}, pluck="material_request")
			) - {None, ""}
	if requests:
		refresh_plans(requests)


def material_request_changed(doc, method=None):
	"""Material Request submitted, stopped or re-opened."""
	refresh_plans([doc.name])


def material_request_saved(doc, method=None):
	"""A Purchase Material Request saved from a plan: link it back, so the plan shows Requested."""
	from upande_ppe.ppe_management.utils import log_event

	plans = {d.ppe_document for d in doc.items if d.get("ppe_document_type") == "PPE Purchase Plan" and d.get("ppe_document")}
	for name in plans:
		if frappe.db.get_value("PPE Purchase Plan", name, "material_request") == doc.name:
			continue
		frappe.db.set_value("PPE Purchase Plan", name, {"material_request": doc.name, **progress_of(doc.name)})
		items = {d.item_code for d in doc.items if d.get("ppe_document") == name}
		for row in frappe.get_all("PPE Purchase Plan Item", filters={"parent": name, "item_code": ["in", list(items)]}, pluck="name"):
			frappe.db.set_value("PPE Purchase Plan Item", row, "material_request", doc.name)
		log_event(_("Purchase request raised"), "Stock", reference=frappe.get_doc("PPE Purchase Plan", name), remarks=doc.name)


def material_request_gone(doc, method=None):
	"""Material Request cancelled or deleted: its plans can request again."""
	from upande_ppe.ppe_management.utils import log_event

	for name in frappe.get_all(
		"PPE Purchase Plan", filters={"material_request": doc.name, "docstatus": 1}, pluck="name"
	):
		frappe.db.set_value("PPE Purchase Plan", name, {"material_request": None, **progress_of(None)})
		frappe.db.sql(
			"update `tabPPE Purchase Plan Item` set material_request = null where parent = %s and material_request = %s",
			(name, doc.name),
		)
		log_event(
			_("Purchase request cancelled") if method == "on_cancel" else _("Purchase request deleted"),
			"Stock",
			reference=frappe.get_doc("PPE Purchase Plan", name),
			remarks=doc.name,
		)
