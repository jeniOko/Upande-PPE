{% include "upande_ppe/ppe_management/doctype/ppe_repair/repair_service.js" %}

frappe.listview_settings["PPE Repair"] = {
	add_fields: ["status", "expected_return_date", "charge_status"],
	has_indicator_for_draft: 1,
	get_indicator: upande_ppe.status_indicator({
		Draft: "red",
		"Sent for Repair": "orange",
		"In Repair": "blue",
		"Ready for Return": "purple",
		"Partly Returned": "yellow",
		"Returned to Employee": "green",
		Overdue: "red",
		Cancelled: "gray",
	}),
	onload(listview) {
		// One purchase request for the repair service of several repairs, for one supplier
		listview.page.add_action_item(__("Request Repair Service"), () => {
			const names = listview.get_checked_items(true);
			if (!names.length) return frappe.msgprint(__("Tick the external repairs to request the service for."));
			upande_ppe.request_repair_service(names, () => listview.refresh());
		});
	},
};
