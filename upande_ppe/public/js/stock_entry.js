// PPE context on Stock Entries. upande_stores owns the biometric buttons; this
// script only adds read-only context and a link back to the PPE document.

const PPE_ENTRY_TYPES = ["PPE Issue", "PPE Return", "PPE Disposal Collection", "PPE Disposal", "PPE Repair Materials"];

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

frappe.ui.form.on("Stock Entry", {
	// Old PPE expected back on replacement: open a new collection, like Issue PPE does,
	// for the store keeper to check against what was handed in, then save and submit
	on_submit(frm) {
		if (frm.doc.stock_entry_type !== "PPE Issue") return;
		frappe
			.xcall("upande_ppe.ppe_management.doctype.ppe_assignment.ppe_assignment.make_old_ppe_collection", {
				stock_entry: frm.doc.name,
			})
			.then((se) => {
				if (se) frappe.set_route("Form", "Stock Entry", se);
			});
	},

	refresh(frm) {
		if (!PPE_ENTRY_TYPES.includes(frm.doc.stock_entry_type)) return;

		add_ppe_document_buttons(frm);

		if (
			["PPE Disposal Collection", "PPE Return"].includes(frm.doc.stock_entry_type) &&
			frm.doc.docstatus === 0 &&
			(frm.doc.items || []).some((d) => d.ppe_assignment_item)
		) {
			frm.set_intro(
				__(
					"Old PPE being handed in. Check it against what the employee has actually brought: delete the rows not brought back (or lower the quantity), then submit. Anything left out stays as Replaced, for Create > Return of Old PPE on the assignment later."
				),
				"orange"
			);
		}

		if (frm.doc.stock_entry_type !== "PPE Issue") return;
		const by_assignment = {};
		(frm.doc.items || []).forEach((d) => {
			if (!d.ppe_assignment) return;
			by_assignment[d.ppe_assignment] = by_assignment[d.ppe_assignment] || {
				employee: d.employee_name || d.employee || "",
				lines: 0,
			};
			by_assignment[d.ppe_assignment].lines += 1;
		});
		const keys = Object.keys(by_assignment);
		if (!keys.length) return;
		const esc = frappe.utils.escape_html;
		const links = keys
			.slice(0, 10)
			.map(
				(a) =>
					`<a href="/app/ppe-assignment/${encodeURIComponent(a)}">${esc(a)}</a> – ${esc(by_assignment[a].employee)} (${
						by_assignment[a].lines
					})`
			)
			.join("<br>");
		const more = keys.length > 10 ? `<br>${__("…and {0} more", [keys.length - 10])}` : "";
		frm.set_intro(`<b>${__("Issuing PPE to")}</b><br>${links}${more}`, "blue");
	},
});
