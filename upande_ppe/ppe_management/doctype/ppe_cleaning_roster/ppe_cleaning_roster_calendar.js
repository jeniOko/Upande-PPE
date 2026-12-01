frappe.views.calendar["PPE Cleaning Roster"] = {
	field_map: {
		start: "next_collection_date",
		end: "next_collection_date",
		id: "name",
		title: "roster_name",
	},
	filters: [{ fieldtype: "Link", fieldname: "company", options: "Company", label: __("Company") }],
	get_css_class: (data) => (data.enabled ? "success" : "default"),
};
