// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.ui.form.on("PPE Disposal", {
	setup(frm) {
		frm.set_query("disposal_warehouses", () => ({ filters: { company: frm.doc.company, is_group: 0 } }));
		frm.get_field("items").grid.cannot_add_rows = true;
	},

	onload(frm) {
		if (frm.is_new() && frm.doc.company && !(frm.doc.disposal_warehouses || []).length) {
			frm.events.company(frm);
		}
	},

	refresh(frm) {
		if (frm.doc.docstatus === 0) {
			frm.add_custom_button(__("Get Items"), () =>
				frm.call({ doc: frm.doc, method: "get_items", freeze: true }).then(() => frm.dirty())
			).addClass("btn-primary");
		}
		// Buying the disposal service: request > RFQ > Purchase Order > Receipt > Invoice (standard ERPNext)
		if (!frm.is_new() && frm.doc.docstatus < 2) {
			if (!frm.doc.service_request) {
				frm.add_custom_button(__("Disposal Service Request"), () => frm.events.request_service(frm), __("Create"));
			} else {
				frm.add_custom_button(
					__("Service Request"),
					() => frappe.set_route("Form", "Material Request", frm.doc.service_request),
					__("View")
				);
			}
		}
		if (frm.doc.docstatus === 0 && !frm.doc.disposer && frm.doc.service_request) {
			frm.set_intro(
				__("The Disposer is filled in from the Purchase Order's supplier once procurement submits it; it is needed to submit."),
				"blue"
			);
		}
		if (frm.doc.docstatus === 1) {
			frm.dashboard.add_indicator(
				frm.doc.disposal_certificate ? __("Certificate attached") : __("Certificate pending"),
				frm.doc.disposal_certificate ? "green" : "orange"
			);
			if (frm.doc.stock_entry) {
				frm.add_custom_button(__("Stock Entry"), () =>
					frappe.set_route("Form", "Stock Entry", frm.doc.stock_entry), __("View"));
			}
		}
	},

	request_service(frm) {
		const go = () =>
			frappe.prompt(
				{ fieldtype: "Date", fieldname: "schedule_date", label: __("Required By"), default: frm.doc.disposal_date, reqd: 1 },
				(v) =>
					frappe
						.xcall("upande_ppe.ppe_management.doctype.ppe_disposal.ppe_disposal.make_service_request", {
							name: frm.doc.name,
							schedule_date: v.schedule_date,
						})
						.then((mr) => {
							frappe.show_alert({ message: __("Draft {0} created for procurement", [mr]), indicator: "green" });
							frappe.set_route("Form", "Material Request", mr);
						}),
				__("Disposal Service Request"),
				__("Create Draft Request")
			);
		frm.is_dirty() ? frm.save().then(go) : go();
	},

	company(frm) {
		if (!frm.doc.company) return;
		frappe
			.xcall("upande_ppe.ppe_management.doctype.ppe_disposal.ppe_disposal.get_default_disposal_warehouse", {
				company: frm.doc.company,
			})
			.then((warehouse) => {
				frm.clear_table("disposal_warehouses");
				if (warehouse) frm.add_child("disposal_warehouses", { warehouse });
				frm.refresh_field("disposal_warehouses");
			});
	},
});

frappe.ui.form.on("PPE Disposal Item", {
	items_remove(frm) {
		frm.set_value("total_qty", (frm.doc.items || []).reduce((a, d) => a + flt(d.qty), 0));
	},
});
