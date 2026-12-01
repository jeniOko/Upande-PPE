// Shared by the PPE Repair form and list: one service request for several repairs

upande_ppe.request_repair_service = (names, after) => {
	frappe.prompt(
		{
			fieldtype: "Date",
			fieldname: "schedule_date",
			label: __("Required By"),
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		(v) =>
			frappe
				.xcall("upande_ppe.ppe_management.doctype.ppe_repair.ppe_repair.make_service_request", {
					names,
					schedule_date: v.schedule_date,
				})
				.then((mr) => {
					after && after();
					frappe.show_alert({ message: __("Draft {0} created", [mr]), indicator: "green" });
					frappe.set_route("Form", "Material Request", mr);
				}),
		__("Request Repair Service for {0} Repairs", [names.length]),
		__("Create Draft Request")
	);
};
