// PPE Audit Log is the single audit view: every holding move, acknowledgement,
// charge decision, stock posting and settings change, newest first.

const PPE_AUDIT_CATEGORY_COLORS = {
	Holding: "blue",
	Acknowledgement: "green",
	Charge: "orange",
	Stock: "purple",
	Approval: "cyan",
	Configuration: "gray",
};

frappe.listview_settings["PPE Audit Log"] = {
	add_fields: ["category", "from_status", "to_status", "reference_doctype", "reference_name", "item_code"],
	hide_name_column: true,
	get_indicator(doc) {
		return [__(doc.category), PPE_AUDIT_CATEGORY_COLORS[doc.category] || "gray", `category,=,${doc.category}`];
	},
	formatters: {
		to_status(value, df, doc) {
			if (!value && !doc.from_status) return "";
			const from = doc.from_status ? `${upande_ppe.holding_pill(doc.from_status)} → ` : "";
			return from + upande_ppe.filterable(upande_ppe.holding_pill(value) || "", "to_status", value);
		},
		event(value, df, doc) {
			const item = doc.item_code ? ` <span class="text-muted">· ${frappe.utils.escape_html(doc.item_code)}</span>` : "";
			return upande_ppe.filterable(frappe.utils.escape_html(value || ""), "event", value) + item;
		},
	},
	onload(listview) {
		listview.page.add_inner_button(__("Open Source Document"), () => {
			const [doc] = listview.get_checked_items();
			if (!doc) return frappe.msgprint(__("Tick one entry first."));
			frappe.db.get_value("PPE Audit Log", doc.name, ["reference_doctype", "reference_name"]).then(({ message }) => {
				if (message?.reference_doctype) frappe.set_route("Form", message.reference_doctype, message.reference_name);
			});
		});
	},
};
