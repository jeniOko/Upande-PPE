// PPE Issue straight from a PPE Material Request

// View buttons for the PPE documents named on the lines (the reference lives on each row)
function add_ppe_document_buttons(frm) {
	const docs = {};
	(frm.doc.items || []).forEach((d) => {
		if (d.ppe_document_type && d.ppe_document) docs[`${d.ppe_document_type}::${d.ppe_document}`] = d;
	});
	const rows = Object.values(docs);
	rows.slice(0, 5).forEach((d) =>
		frm.add_custom_button(
			rows.length === 1 ? __(d.ppe_document_type) : `${__(d.ppe_document_type)} ${d.ppe_document}`,
			() => frappe.set_route("Form", d.ppe_document_type, d.ppe_document),
			__("View")
		)
	);
}

frappe.ui.form.on("Material Request", {
	refresh(frm) {
		add_ppe_document_buttons(frm);
		const assignments = [...new Set((frm.doc.items || []).map((d) => d.ppe_assignment).filter(Boolean))];
		if (!assignments.length) return;

		frm.dashboard.add_comment(
			__("PPE for {0} assignment(s): {1}", [
				assignments.length,
				assignments
					.slice(0, 8)
					.map((a) => `<a href="/app/ppe-assignment/${encodeURIComponent(a)}">${frappe.utils.escape_html(a)}</a>`)
					.join(", ") + (assignments.length > 8 ? " …" : ""),
			]),
			"blue",
			true
		);

		if (
			frm.doc.docstatus === 1 &&
			frm.doc.material_request_type === "Material Issue" &&
			frm.doc.status !== "Stopped" &&
			flt(frm.doc.per_ordered) < 100 &&
			frappe.model.can_create("Stock Entry")
		) {
			frm.add_custom_button(
				__("PPE Issue"),
				() =>
					frappe.model.open_mapped_doc({
						method: "upande_ppe.ppe_management.stock.make_ppe_issue",
						frm,
					}),
				__("Create")
			);
			frm.page.set_inner_btn_group_as_primary(__("Create"));
		}
		// One way to issue PPE: ERPNext's own Issue Material would skip the PPE assignment lines
		frm.remove_custom_button(__("Issue Material"), __("Create"));
		frm.custom_make_buttons = { ...(frm.custom_make_buttons || {}), "Stock Entry": "PPE Issue" };
	},
});
