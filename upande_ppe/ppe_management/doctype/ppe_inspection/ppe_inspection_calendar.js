// Planned and scheduled checks by due date
frappe.views.calendar["PPE Inspection"] = {
	field_map: {
		start: "scheduled_date",
		end: "scheduled_date",
		id: "name",
		title: "employee_name",
		allDay: "allDay",
	},
	filters: [{ fieldtype: "Link", fieldname: "employee", options: "Employee", label: __("Employee") }],
	get_events_method: "frappe.desk.calendar.get_events",
};
