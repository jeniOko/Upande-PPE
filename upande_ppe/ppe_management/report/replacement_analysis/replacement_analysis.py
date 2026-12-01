# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import flt

from upande_ppe.ppe_management.report.common import apply, category_bar, col, prepare


def execute(filters=None):
	filters = prepare(filters)
	group_by = filters.get("group_by") or "Reason and Department"
	second = {"Reason and Department": "department", "Reason and Item": "item_code"}.get(group_by)

	ai = frappe.qb.DocType("PPE Assignment Item")
	pa = frappe.qb.DocType("PPE Assignment")
	q = (
		frappe.qb.from_(ai)
		.join(pa)
		.on(ai.parent == pa.name)
		.select(
			ai.replacement_reason,
			pa.department,
			ai.item_code,
			ai.item_name,
			ai.qty,
			ai.amount,
			ai.early_replacement,
			ai.life_used_percent,
			ai.applicable_to_cost_recovery,
		)
		.where((pa.docstatus == 1) & ai.replacement_reason.isnotnull() & (ai.replacement_reason != ""))
	)
	q = apply(
		q,
		filters,
		assignment=pa,
		company=pa.company,
		employee=pa.employee,
		date=pa.posting_date,
		item_group=ai.item_group,
		item=ai.item_code,
	)

	groups = {}
	for r in q.run(as_dict=True):
		key = (r.replacement_reason, r.get(second) if second else None)
		g = groups.setdefault(
			key,
			frappe._dict(
				replacement_reason=r.replacement_reason,
				dimension=r.get(second) if second else None,
				item_name=r.item_name if second == "item_code" else None,
				count=0,
				qty=0,
				value=0,
				early=0,
				chargeable=0,
				life_used=[],
			),
		)
		g.count += 1
		g.qty += flt(r.qty)
		g.value += flt(r.amount)
		g.early += 1 if r.early_replacement else 0
		g.chargeable += 1 if r.applicable_to_cost_recovery else 0
		if flt(r.life_used_percent):
			g.life_used.append(flt(r.life_used_percent))

	data = []
	for g in sorted(groups.values(), key=lambda g: (-g.count, g.replacement_reason)):
		g.avg_life_used = flt(sum(g.life_used) / len(g.life_used), 1) if g.life_used else None
		del g["life_used"]
		data.append(g)

	columns = [col("replacement_reason", "Reason", width=200)]
	if second == "department":
		columns.append(
			{
				"fieldname": "dimension",
				"label": _("Department"),
				"fieldtype": "Link",
				"options": "Department",
				"width": 170,
			}
		)
	elif second == "item_code":
		columns.append(
			{
				"fieldname": "dimension",
				"label": _("Item"),
				"fieldtype": "Link",
				"options": "Item",
				"width": 150,
			}
		)
		columns.append(col("item_name", "Item Name", width=170))
	columns += [
		col("count", "Replacements", "Int", 110),
		col("qty", "Qty", "Float", 80),
		col("value", "Issued Value", "Currency", 130),
		col("early", "Early Replacements", "Int", 140),
		col("avg_life_used", "Avg Life Used (%)", "Percent", 130),
		col("chargeable", "Applicable to Recovery", "Int", 150),
	]

	by_reason = {}
	for g in data:
		by_reason[g.replacement_reason] = by_reason.get(g.replacement_reason, 0) + g.count
	chart = category_bar([_(r or "No Reason") for r in by_reason], list(by_reason.values()))
	summary = [
		{"value": sum(g.count for g in data), "label": _("Replacements"), "datatype": "Int"},
		{"value": sum(g.early for g in data), "label": _("Early"), "datatype": "Int", "indicator": "Orange"},
		{"value": sum(g.value for g in data), "label": _("Value"), "datatype": "Currency"},
	]
	return columns, data, None, chart, summary
