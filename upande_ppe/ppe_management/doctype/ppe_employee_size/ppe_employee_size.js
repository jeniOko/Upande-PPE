// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

// The Size offers the values the chosen Size Type allows
frappe.ui.form.on("PPE Employee Size", {
	refresh(frm) {
		frm.trigger("attribute");
	},

	attribute(frm) {
		if (!frm.doc.attribute) return;
		frappe
			.xcall("upande_ppe.ppe_management.sizes.get_attribute_values", { attribute: frm.doc.attribute })
			.then((values) =>
				frm.set_df_property("size", "description", values.length ? __("One of: {0}", [values.slice(0, 40).join(", ")]) : "")
			);
	},
});
