frappe.listview_settings["PPE Disposal"] = {
	add_fields: ["status", "disposal_certificate"],
	has_indicator_for_draft: 1,
	get_indicator: upande_ppe.status_indicator({ Draft: "red", Disposed: "green", Cancelled: "gray" }),
	formatters: {
		disposal_certificate(value) {
			return upande_ppe.filterable(
				value ? upande_ppe.pill(__("Certificate"), "green") : upande_ppe.pill(__("No certificate"), "orange"),
				"disposal_certificate",
				null,
				value ? "disposal_certificate,is,set" : "disposal_certificate,is,not set"
			);
		},
	},
};
