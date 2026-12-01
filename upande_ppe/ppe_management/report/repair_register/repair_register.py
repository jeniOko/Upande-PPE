# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import flt

from upande_ppe.ppe_management.report.common import apply, col, link, prepare


def execute(filters=None):
	filters = prepare(filters)
	r = frappe.qb.DocType("PPE Repair")
	ri = frappe.qb.DocType("PPE Repair Item")
	pa = frappe.qb.DocType("PPE Assignment")
	q = (
		frappe.qb.from_(ri)
		.join(r)
		.on(ri.parent == r.name)
		.left_join(pa)
		.on(ri.ppe_assignment == pa.name)
		.select(
			r.name.as_("ppe_repair"),
			r.repair_date,
			r.status,
			r.repaired_by,
			r.repairer,
			r.service_provider,
			ri.employee,
			ri.employee_name,
			pa.department,
			ri.item_code,
			ri.item_name,
			ri.qty,
			ri.reason,
			ri.fault_description,
			ri.source,
			ri.repair_outcome,
			ri.line_status,
			ri.line_cost,
			ri.applicable_to_cost_recovery,
			ri.returned_on,
		)
		.where(r.docstatus == 1)
		.orderby(r.repair_date, order=frappe.qb.desc)
	)
	if filters.get("repair_outcome"):
		q = q.where(ri.repair_outcome == filters.repair_outcome)
	q = apply(
		q,
		filters,
		assignment=pa,
		company=r.company,
		employee=ri.employee,
		date=r.repair_date,
		item=ri.item_code,
	)
	data = q.run(as_dict=True)
	for d in data:
		d.repaired_by_name = d.service_provider or (
			frappe.get_cached_value("Employee", d.repairer, "employee_name") if d.repairer else None
		)

	columns = [
		link("ppe_repair", "Repair", "PPE Repair", 150),
		col("repair_date", "Date", "Date", 100),
		link("employee", "Employee", "Employee", 110),
		col("employee_name", "Employee Name", width=150),
		link("department", "Department", "Department", 130),
		col("item_name", "Item", width=160),
		col("reason", "Reason", width=150),
		col("fault_description", "Fault", width=200),
		col("source", "Source", width=90),
		col("repaired_by", "Repaired By", width=110),
		col("repaired_by_name", "Repairer / Service", width=150),
		col("repair_outcome", "Outcome", width=110),
		col("line_status", "Line Status", width=110),
		col("line_cost", "Cost", "Currency", 110),
		col("applicable_to_cost_recovery", "Recoverable", "Check", 90),
		col("returned_on", "Returned On", "Datetime", 140),
	]
	repaired = sum(1 for d in data if d.repair_outcome == "Repaired")
	beyond = sum(1 for d in data if d.repair_outcome == "Beyond Repair")
	total = sum(flt(d.line_cost) for d in data)
	employees = len({d.employee for d in data})
	summary = [
		{"value": repaired, "label": _("Repaired"), "datatype": "Int", "indicator": "Green"},
		{"value": beyond, "label": _("Beyond Repair"), "datatype": "Int", "indicator": "Red"},
		{"value": total, "label": _("Repair Cost"), "datatype": "Currency"},
		{
			"value": flt(total / employees, 2) if employees else 0,
			"label": _("Cost per Employee"),
			"datatype": "Currency",
		},
	]
	chart = {
		"data": {"labels": [_("Repaired"), _("Beyond Repair")], "datasets": [{"values": [repaired, beyond]}]},
		"type": "donut",
		"colors": ["#29cd42", "#e03636"],
	}
	return columns, data, None, chart, summary
