// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

const PLAN_METHOD = "upande_ppe.ppe_management.doctype.ppe_purchase_plan.ppe_purchase_plan";

frappe.ui.form.on("PPE Purchase Plan", {
	setup(frm) {
		const store_query = () => ({ filters: { company: frm.doc.company, is_group: 0 } });
		["warehouse", "receiving_warehouse", "hiring_warehouse"].forEach((f) => frm.set_query(f, store_query));
	},

	onload(frm) {
		if (frm.is_new() && !frm.doc.plan_date) frm.events.set_plan_date(frm);
	},

	// Plan Up To from PPE Settings > Company Defaults > Purchase Planning Months (3 when blank)
	set_plan_date(frm) {
		if (!frm.doc.company || frm.doc.docstatus !== 0) return;
		frappe
			.xcall(`${PLAN_METHOD}.get_default_plan_date`, { company: frm.doc.company, posting_date: frm.doc.posting_date })
			.then((date) => frm.set_value("plan_date", date));
	},

	posting_date(frm) {
		if (frm.is_new()) frm.events.set_plan_date(frm);
	},

	refresh(frm) {
		frm.set_df_property("items", "cannot_add_rows", true);
		frm.set_df_property("sources", "cannot_add_rows", true);
		frm.set_df_property("sources", "cannot_delete_rows", true);

		if (frm.doc.docstatus === 0) {
			frm.add_custom_button(__("Calculate"), () => frm.events.calculate(frm)).addClass("btn-primary");
		}
		if (frm.doc.docstatus === 1 && !frm.doc.material_request && frappe.model.can_create("Material Request")) {
			frm.add_custom_button(__("Purchase Material Request"), () => frm.events.create_material_request(frm), __("Create"));
			frm.page.set_inner_btn_group_as_primary(__("Create"));
		}
		if (frm.doc.material_request) {
			frm.add_custom_button(__("Purchase Request"), () => frappe.set_route("Form", "Material Request", frm.doc.material_request), __("View"));
		}
		frm.events.show_summary(frm);
		upande_ppe.render_activity(frm);
	},

	company(frm) {
		["warehouse", "receiving_warehouse", "hiring_warehouse"].forEach((f) => frm.set_value(f, null));
		if (frm.is_new()) frm.events.set_plan_date(frm);
	},

	calculate(frm) {
		if (!frm.doc.company || !frm.doc.plan_date) {
			frappe.msgprint(__("Set the Company and Plan Up To first."));
			return;
		}
		frm.call({ method: "recalculate", doc: frm.doc, freeze: true, freeze_message: __("Working out what is needed...") }).then(() => {
			frm.dirty();
			frm.save().then(() => {
				const lines = (frm.doc.items || []).length;
				frappe.show_alert({
					message: lines
						? __("{0} items planned, {1} to buy", [lines, format_number(frm.doc.total_purchase_qty)])
						: __("Nothing is needed up to {0}", [frappe.datetime.str_to_user(frm.doc.plan_date)]),
					indicator: lines ? "green" : "blue",
				});
			});
		});
	},

	// What the numbers add up to, and the lines purchasing will not get, above the items
	show_summary(frm) {
		frm.dashboard.clear_headline();
		const unsized = (frm.doc.items || []).filter((d) => d.needs_size && flt(d.purchase_qty) > 0);
		if (unsized.length) {
			frm.dashboard.set_headline_alert(
				__("{0} sized items have no size history to split them by and are left off the purchase request: {1}. Add their sizes on the request by hand.", [
					unsized.length,
					unsized.map((d) => d.item_name || d.item_code).join(", "),
				]),
				"orange"
			);
		}
	},

	// Opens an unsaved request: the user checks it, fills in anything their setup requires, and saves
	create_material_request(frm) {
		frappe.model.open_mapped_doc({ method: `${PLAN_METHOD}.make_material_request`, frm });
	},
});

frappe.ui.form.on("PPE Purchase Plan Item", {
	purchase_qty(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (flt(row.purchase_qty) < 0) frappe.model.set_value(cdt, cdn, "purchase_qty", 0);
		frm.set_value(
			"total_purchase_qty",
			(frm.doc.items || []).filter((d) => !d.needs_size).reduce((sum, d) => sum + flt(d.purchase_qty), 0)
		);
	},
});
