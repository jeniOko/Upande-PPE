// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.ui.form.on("PPE Inspection Template", {
	setup(frm) {
		frm.set_query("item_code", upande_ppe.ppe_item_filter_query);
	},

	refresh(frm) {
		if (!frm.is_new()) {
			frm.add_custom_button(
				__("Inspections"),
				() => frappe.set_route("List", "PPE Inspection", { inspection_template: frm.doc.name }),
				__("View")
			);
		}
	},
	frequency(frm) {
		if (frm.doc.frequency !== "Custom") frm.set_value("custom_frequency_days", 0);
	},
});
