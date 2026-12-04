frappe.listview_settings["PPE Exit Clearance"] = {
	add_fields: ["status", "charge_status", "amount_to_recover"],
	has_indicator_for_draft: 1,
	get_indicator: upande_ppe.status_indicator({
		Draft: "red",
		"Pending Return": "orange",
		"Partly Returned": "yellow",
		"Pending Recovery": "purple",
		"On Hold": "orange",
		Cleared: "green",
		Closed: "darkgrey",
		Cancelled: "red",
	}),
};
