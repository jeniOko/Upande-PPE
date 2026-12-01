frappe.listview_settings["Bulk PPE Assignment"] = {
	add_fields: ["status"],
	has_indicator_for_draft: 1,
	get_indicator: upande_ppe.status_indicator({
		Draft: "red",
		Submitted: "blue",
		"In Progress": "orange",
		Completed: "green",
		"Partly Failed": "red",
		Cancelled: "red",
	}),
};
