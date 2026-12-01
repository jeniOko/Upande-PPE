// PPE on the Employee form: card, new assignment, activity and current holdings

frappe.ui.form.on("Employee", {
	refresh(frm) {
		if (frm.is_new()) return;
		const group = __("PPE");
		frm.add_custom_button(__("PPE Card"), () => upande_ppe.open_print(frm, "PPE Card"), group);
		frm.add_custom_button(__("Email PPE Card"), () => upande_ppe.email_form(frm, "PPE Card"), group);
		if (frappe.model.can_create("PPE Assignment")) {
			frm.add_custom_button(
				__("New PPE Assignment"),
				() => frappe.new_doc("PPE Assignment", { employee: frm.doc.name }),
				group
			);
		}
		if (frappe.model.can_read("PPE Audit Log")) {
			frm.add_custom_button(__("PPE Activity"), () => show_ppe_activity(frm), group);
		}
		if (frappe.model.can_read("PPE Assignment")) {
			frappe
				.xcall("upande_ppe.ppe_management.utils.get_current_holdings", { employee: frm.doc.name })
				.then((rows) => {
					if (!rows.length) return;
					const expired = rows.filter((r) =>
						["Expired", "Due for Replacement"].includes(r.holding_status)
					).length;
					frm.dashboard.add_indicator(__("PPE held: {0}", [rows.length]), "blue");
					if (expired) frm.dashboard.add_indicator(__("PPE due or expired: {0}", [expired]), "orange");
				});
		}
	},
});

function show_ppe_activity(frm) {
	const d = new frappe.ui.Dialog({
		title: __("PPE Activity – {0}", [frm.doc.employee_name]),
		size: "extra-large",
		fields: [{ fieldtype: "HTML", fieldname: "activity_html" }],
	});
	d.show();
	const field = d.get_field("activity_html");
	field.$wrapper.html(`<div class="text-muted small">${__("Loading…")}</div>`);
	frappe
		.xcall("upande_ppe.ppe_management.utils.get_activity", { doctype: "Employee", name: frm.doc.name })
		.then((rows) => upande_ppe.draw_activity(field.$wrapper, rows));
}
