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
		if (frappe.model.can_read("PPE Employee Size")) {
			frm.add_custom_button(__("PPE Sizes"), () => edit_ppe_sizes(frm), group);
			frappe
				.xcall("upande_ppe.ppe_management.sizes.get_employee_size_sheet", { employee: frm.doc.name })
				.then((rows) => {
					const known = rows.filter((r) => r.size);
					if (known.length) {
						frm.dashboard.add_indicator(
							__("PPE sizes: {0}", [known.map((r) => `${r.attribute} ${r.size}`).join(" · ")]),
							"gray"
						);
					} else if (rows.length) {
						frm.dashboard.add_indicator(__("PPE sizes not recorded"), "orange");
					}
				});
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

// One size per size type the PPE items come in (Shoe Size, Overall Size …). Kits then
// fill in the right size on every request; sizes picked on requests are kept here too.
function edit_ppe_sizes(frm) {
	frappe.xcall("upande_ppe.ppe_management.sizes.get_employee_size_sheet", { employee: frm.doc.name }).then((rows) => {
		if (!rows.length) {
			frappe.msgprint(
				__("No PPE item comes in sizes yet. Make the item a template with variants (Item > Has Variants, with an Item Attribute such as Shoe Size), then its sizes can be recorded here."),
				__("PPE Sizes")
			);
			return;
		}
		const can_edit = frappe.model.can_write("PPE Employee Size");
		const esc = frappe.utils.escape_html;
		const fields = rows.map((r) => ({
			fieldtype: "Select",
			fieldname: frappe.scrub(r.attribute),
			label: __(r.attribute),
			options: ["", ...r.values],
			default: r.size || "",
			read_only: can_edit ? 0 : 1,
			description: [
				r.items.length ? __("For: {0}", [r.items.slice(0, 6).map(esc).join(", ") + (r.items.length > 6 ? "…" : "")]) : "",
				r.reference_name
					? __("Last picked on {0}", [`<a href="/app/${frappe.router.slug(r.reference_doctype)}/${encodeURIComponent(r.reference_name)}">${esc(r.reference_name)}</a>`])
					: r.updated_on
						? __("Updated {0}", [frappe.datetime.str_to_user(r.updated_on)])
						: "",
			]
				.filter(Boolean)
				.join(" · "),
		}));
		const d = new frappe.ui.Dialog({
			title: __("PPE Sizes – {0}", [frm.doc.employee_name]),
			fields,
			primary_action_label: can_edit ? __("Save") : __("Close"),
			primary_action(values) {
				if (!can_edit) return d.hide();
				const sizes = {};
				rows.forEach((r) => (sizes[r.attribute] = values[frappe.scrub(r.attribute)] || ""));
				frappe.xcall("upande_ppe.ppe_management.sizes.save_employee_sizes", { employee: frm.doc.name, sizes }).then(() => {
					d.hide();
					frappe.show_alert({ message: __("PPE sizes saved"), indicator: "green" });
					frm.refresh();
				});
			},
		});
		d.show();
	});
}
