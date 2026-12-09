// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

const KIT_CRITERIA = ["department", "designation", "branch", "employment_type", "gender"];

frappe.ui.form.on("PPE Kit", {
	setup(frm) {
		frm.set_query("item_code", "items", () => ({
			query: "upande_ppe.ppe_management.utils.ppe_item_query",
			filters: { include_templates: 1 },
		}));
		frm.set_query("department", () => ({ filters: { company: frm.doc.company } }));
		frm.set_query("alternative_item", "items", () => ({
			query: "upande_ppe.ppe_management.utils.ppe_item_query",
			filters: { include_templates: 1 },
		}));
	},

	refresh(frm) {
		const filled = KIT_CRITERIA.filter((c) => frm.doc[c]);
		if (!frm.is_new()) {
			frm.dashboard.add_indicator(
				frm.doc.disposable_kit
					? __("Disposable kit: picked on the assignment (Get > Disposable Kit)")
					: filled.length
					? __("Specific kit: {0} criteria", [filled.length])
					: __("Company-wide base kit"),
				frm.doc.disposable_kit ? "orange" : filled.length ? "blue" : "gray"
			);
		}
		frm.add_custom_button(__("Preview Matching Employees"), () => frm.events.preview(frm));
	},

	preview(frm) {
		if (!frm.doc.company) return frappe.msgprint(__("Set the Company first."));
		const filters = { status: "Active", company: frm.doc.company };
		KIT_CRITERIA.forEach((c) => {
			if (frm.doc[c]) filters[c] = frm.doc[c];
		});
		frappe.db
			.get_list("Employee", { filters, fields: ["name", "employee_name", "designation"], limit: 500, order_by: "employee_name" })
			.then((rows) => {
				const base = !KIT_CRITERIA.some((c) => frm.doc[c]);
				const list = rows
					.slice(0, 50)
					.map((r) => `<li>${frappe.utils.escape_html(r.employee_name)} <span class="text-muted">${r.name}${r.designation ? " · " + frappe.utils.escape_html(r.designation) : ""}</span></li>`)
					.join("");
				frappe.msgprint({
					title: __("{0} Active Employees Match", [rows.length >= 500 ? "500+" : rows.length]),
					message:
						(base
							? `<p class="text-muted">${__("This is a base kit: it is added to every employee's specific kit in {0}.", [frm.doc.company])}</p>`
							: `<p class="text-muted">${__("Employees also matched by a more specific kit get that kit instead.")}</p>`) +
						(list ? `<ul>${list}</ul>` : "") +
						(rows.length > 50 ? `<p class="text-muted">${__("…and {0} more", [rows.length - 50])}</p>` : ""),
					indicator: rows.length ? "blue" : "orange",
				});
			});
	},
});

frappe.ui.form.on("PPE Kit Item", {
	item_code(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (!row.item_code) return;
		frappe.xcall("upande_ppe.ppe_management.utils.item_has_sizes", { item_code: row.item_code }).then((sized) => {
			if (sized) {
				frappe.show_alert({
					message: __("{0} is sized: each employee gets the variant matching their PPE size.", [row.item_code]),
					indicator: "blue",
				});
			}
		});
	},
});
