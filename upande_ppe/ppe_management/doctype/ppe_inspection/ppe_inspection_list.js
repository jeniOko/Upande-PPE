frappe.listview_settings["PPE Inspection"] = {
	add_fields: ["outcome", "docstatus", "scheduled_date", "inspection_type"],
	has_indicator_for_draft: 1,
	get_indicator(doc) {
		if (doc.docstatus === 0 && doc.scheduled_date) {
			return doc.scheduled_date < frappe.datetime.get_today()
				? [__("Overdue"), "red", `scheduled_date,<,${frappe.datetime.get_today()}`]
				: [__("Scheduled"), "blue", "docstatus,=,0"];
		}
		if (doc.docstatus === 0) return [__("Draft"), "red", "docstatus,=,0"];
		if (doc.docstatus === 2) return [__("Cancelled"), "gray", "docstatus,=,2"];
		const colors = { "Fit for Use": "green", "Fit – Monitor": "orange", "Unfit – Replace": "red" };
		return [__(doc.outcome), colors[doc.outcome] || "gray", `outcome,=,${doc.outcome}`];
	},
};
