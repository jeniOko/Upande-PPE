frappe.listview_settings["PPE Cleaning"] = {
	add_fields: ["status", "expected_return_date"],
	has_indicator_for_draft: 1,
	get_indicator: upande_ppe.status_indicator({
		Draft: "red",
		Collected: "orange",
		"Cleaning in Progress": "blue",
		"Ready for Return": "cyan",
		"Partly Returned to Employees": "yellow",
		"Returned to Employees": "green",
		Overdue: "red",
		Cancelled: "gray",
	}),
};
