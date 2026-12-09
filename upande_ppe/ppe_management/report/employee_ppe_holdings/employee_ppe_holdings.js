// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.query_reports["Employee PPE Holdings"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_months(frappe.datetime.month_start(), -2),
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
		},
		{ fieldname: "department", label: __("Department"), fieldtype: "Link", options: "Department" },
		{ fieldname: "designation", label: __("Designation"), fieldtype: "Link", options: "Designation" },
		{ fieldname: "branch", label: __("Branch"), fieldtype: "Link", options: "Branch" },
		{
			fieldname: "item_group",
			label: __("Item Group"),
			fieldtype: "Autocomplete",
			// PPE item groups only (and the groups under them)
			get_query: () => ({ query: "upande_ppe.ppe_management.utils.ppe_filter_options", params: { kind: "item_group" } }),
		},
		{
			fieldname: "item_code",
			label: __("Item"),
			fieldtype: "Autocomplete",
			// PPE items only; a sized item also covers its sizes
			get_query: () => ({ query: "upande_ppe.ppe_management.utils.ppe_filter_options", params: { kind: "item" } }),
		},
		{ fieldname: "employee", label: __("Employee"), fieldtype: "Link", options: "Employee" },
		{
			fieldname: "status",
			label: __("Holding Status"),
			fieldtype: "MultiSelectList",
			get_data: () =>
				["In Use", "In Cleaning", "In Repair", "Due for Replacement", "Expired", "Replaced", "Lost",
					"Returned", "Returned to Stock", "Written Off", "Disposed", "Consumed"].map((s) => ({ value: s, description: "" })),
			default: ["In Use", "In Cleaning", "In Repair", "Due for Replacement", "Expired"],
		},
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (data && ["holding_status", "status", "issue", "row_status", "outcome"].includes(column.fieldname) && data[column.fieldname]) {
			const colors = Object.assign({}, upande_ppe.HOLDING_COLORS, {
				Missing: "red", Unacknowledged: "orange", Overdue: "red", Done: "green", Pending: "blue",
				Skipped: "gray", "Fit for Use": "green", "Fit – Monitor": "orange", "Unfit – Replace": "red",
			});
			const c = colors[data[column.fieldname]];
			if (c) value = upande_ppe.pill(data[column.fieldname], c);
		}
		return value;
	},
};
