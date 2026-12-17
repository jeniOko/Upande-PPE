frappe.listview_settings["PPE Purchase Plan"] = {
	add_fields: ["status", "per_ordered", "per_received", "material_request"],
	has_indicator_for_draft: 1,
	get_indicator: upande_ppe.status_indicator({
		Draft: "red",
		Planned: "orange",
		Requested: "yellow",
		"Partly Ordered": "purple",
		Ordered: "blue",
		"Partly Received": "cyan",
		Received: "green",
		Stopped: "darkgrey",
		Cancelled: "gray",
	}),
};
