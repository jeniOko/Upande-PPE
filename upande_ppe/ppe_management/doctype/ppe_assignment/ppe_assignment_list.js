frappe.listview_settings["PPE Assignment"] = {
	add_fields: ["status", "acknowledgement_status", "charge_status", "cover_status", "cover_for"],
	has_indicator_for_draft: 1,
	get_indicator: upande_ppe.status_indicator({
		Draft: "red",
		"Pending Approval": "orange",
		Approved: "green",
		Rejected: "darkgrey",
		"Partly Issued": "yellow",
		Issued: "green",
		"On Hold": "orange",
		Closed: "gray",
		Cancelled: "red",
	}),
	formatters: {
		assignment_type(value, df, doc) {
			const html =
				value === "Temporary Cover" && doc.cover_status === "On Cover"
					? `${__(value)} ${upande_ppe.pill(doc.cover_for === "Visitor" ? __("Visitor") : __("On Cover"), "orange")}`
					: __(value);
			return upande_ppe.filterable(html, "assignment_type", value);
		},
		acknowledgement_status(value) {
			if (value === "Not Required") return "";
			const c = { Pending: "orange", Acknowledged: "green", Refused: "red" }[value];
			return upande_ppe.filterable(value ? upande_ppe.pill(value, c) : "", "acknowledgement_status", value);
		},
	},
};
