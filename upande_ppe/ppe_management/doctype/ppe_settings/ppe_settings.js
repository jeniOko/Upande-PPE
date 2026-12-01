// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.ui.form.on("PPE Settings", {
	setup(frm) {
		const by_company = (extra) => (doc, cdt, cdn) => ({
			filters: Object.assign({ company: locals[cdt][cdn].company, is_group: 0 }, extra || {}),
		});
		frm.set_query("issue_warehouse", "company_defaults", by_company());
		frm.set_query("disposal_warehouse", "company_defaults", by_company());
		frm.set_query("default_cost_center", "company_defaults", by_company());
		frm.set_query("ppe_policy", "company_defaults", () => ({ filters: { disabled: 0, hr: 1 } }));
		frm.set_query("repair_service_item", () => ({ filters: { is_stock_item: 0, is_purchase_item: 1, disabled: 0 } }));
		frm.set_query("ppe_expense_account", "company_defaults", by_company({ root_type: "Expense" }));
		frm.set_query("employee_recovery_receivable_account", "company_defaults", by_company({ account_type: "Receivable" }));
		frm.set_query("ppe_recovery_account", "company_defaults", by_company());
		frm.set_query("ppe_deduction_salary_component", () => ({ filters: { type: "Deduction" } }));
	},

	refresh(frm) {
		frm.events.render_checklist(frm);
		frm.add_custom_button(__("Open PPE Workspace"), () => frappe.set_route("ppe"));
	},

	render_checklist(frm) {
		const doc = frm.doc;
		const complete = (doc.company_defaults || []).some(
			(d) => d.disposal_warehouse && d.ppe_expense_account
		);
		const steps = [
			[__("PPE item groups chosen"), (doc.ppe_item_groups || []).length > 0],
			[__("Company defaults: disposal warehouse and PPE expense account (issue warehouse optional)"), complete],
			[__("Replacement reasons in place"), (doc.replacement_reasons || []).some((r) => !r.disabled)],
			[
				__("Cost recovery: deduction component and recovery accounts"),
				!doc.enable_ppe_charges ||
					(doc.ppe_deduction_salary_component &&
						(doc.company_defaults || []).every((d) => d.ppe_recovery_account && d.employee_recovery_receivable_account)),
			],
		];
		const done = steps.filter((s) => s[1]).length;
		const html = steps
			.map(
				([label, ok]) =>
					`<div>${ok ? "✓" : "○"} <span class="${ok ? "text-muted" : ""}">${frappe.utils.escape_html(label)}</span></div>`
			)
			.join("");
		frm.set_intro(
			`<b>${__("Setup: {0} of {1} done", [done, steps.length])}</b><div class="mt-1">${html}</div>`,
			done === steps.length ? "green" : "orange"
		);
	},

	enable_ppe_charges(frm) {
		if (frm.doc.enable_ppe_charges) {
			frappe.msgprint({
				title: __("Before Switching On Charges"),
				message: __(
					"OSHA 2007 s.6 bars deductions for PPE provided under the Act. Charges here apply only to loss or damage through the employee's own fault, after show-cause and signed consent (Employment Act s.19). Confirm the client's position with their HR or legal advisor."
				),
				indicator: "orange",
			});
		}
	},
});

frappe.ui.form.on("PPE Company Default", {
	company(frm, cdt, cdn) {
		["issue_warehouse", "disposal_warehouse", "default_cost_center", "ppe_expense_account",
			"employee_recovery_receivable_account", "ppe_recovery_account"].forEach((f) =>
			frappe.model.set_value(cdt, cdn, f, null)
		);
	},
});
