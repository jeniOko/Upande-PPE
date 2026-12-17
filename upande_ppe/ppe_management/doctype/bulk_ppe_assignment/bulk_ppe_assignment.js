// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

const BULK_METHOD = "upande_ppe.ppe_management.doctype.bulk_ppe_assignment.bulk_ppe_assignment";
const ROW_COLORS = { Pending: "orange", Created: "green", Failed: "red" };

frappe.ui.form.on("Bulk PPE Assignment", {
	// Accounting Dimensions: company defaults and filters, as on ERPNext's own forms
	setup_dimensions(frm) {
		erpnext.accounts?.dimensions?.setup_dimension_filters(frm, frm.doctype);
	},

	company(frm) {
		erpnext.accounts?.dimensions?.update_dimension(frm, frm.doctype);
	},

	setup(frm) {
		upande_ppe.set_ppe_item_query(frm, "items");
		frm.set_query("employee", "items", () => ({ filters: { company: frm.doc.company, status: "Active" } }));
		frm.set_query("issue_warehouse", () => ({ filters: { company: frm.doc.company, is_group: 0 } }));
		frm.set_query("warehouse", "items", () => ({ filters: { company: frm.doc.company, is_group: 0 } }));
		frm.get_field("items").grid.get_docfield("row_status").formatter = (v) => upande_ppe.pill(v, ROW_COLORS[v]);
		// Set before the grid draws, so the header and rows agree
		const wh = frappe.meta.get_docfield("Bulk PPE Assignment Item", "warehouse");
		if (wh) wh.hidden = upande_ppe.settings().warehouse_per_item_row ? 0 : 1;
	},

	is_opening(frm) {
		if (frm.doc.is_opening === "Yes" && frm.doc.assignment_type === "Replacement") {
			frm.set_value("assignment_type", "Initial Issue");
		}
		frm.refresh_field("items");
		frm.refresh();
	},

	onload(frm) {
		frm.events.setup_dimensions(frm);
		upande_ppe.setup_reason_field(frm, "replacement_reason", "items");
		frappe.realtime.on("ppe_bulk_progress", (data) => {
			if (data.name !== frm.doc.name) return;
			if (data.finished) {
				frappe.hide_progress();
				frm.reload_doc();
			} else {
				frappe.show_progress(__("Creating assignments"), data.done, data.total, __("{0} of {1} employees", [data.done, data.total]));
			}
		});
	},

	refresh(frm) {
		upande_ppe.setup_reason_field(frm, "replacement_reason", "items");
		frm.events.render_summary(frm);
		frm.events.add_buttons(frm);
		frm.events.size_button(frm);
		if (frm.doc.is_opening === "Yes" && frm.doc.docstatus === 0) {
			frm.set_intro(
				__("Opening entry: PPE employees already had before this system. Enter the date each row was issued (Set Issue Date fills many at once). Each employee gets one opening assignment."),
				"blue"
			);
		}
		if (frm.doc.status === "In Progress") {
			frm.set_intro(__("Assignments are being created in the background. This page refreshes when done."), "blue");
		}
	},

	render_summary(frm) {
		const items = frm.doc.items || [];
		const field = frm.get_field("summary_html");
		if (!items.length) {
			field.$wrapper.html(
				`<div class="text-muted small">${__("Use the Get buttons to fill the table, or add rows by hand.")}</div>`
			);
			return;
		}
		const tiles = [
			[__("Employees"), new Set(items.map((d) => d.employee)).size],
			[__("Lines"), items.length],
			[__("Created"), new Set(items.filter((d) => d.created_assignment).map((d) => d.created_assignment)).size],
			[__("Failed Rows"), items.filter((d) => d.row_status === "Failed").length],
		];
		field.$wrapper.html(
			`<div class="ppe-summary">${tiles
				.map(
					([label, value]) =>
						`<div class="ppe-stat"><div class="ppe-stat-value">${value}</div><div class="ppe-stat-label">${label}</div></div>`
				)
				.join("")}</div>`
		);
	},

	add_buttons(frm) {
		const doc = frm.doc;
		if (doc.docstatus === 0) {
			const get = __("Get");
			const opening = doc.is_opening === "Yes";
			frm.add_custom_button(__("Employees and Kits"), () => frm.events.fill(frm, "get_employees_and_kits"), get);
			if (!opening) {
				frm.add_custom_button(__("Due Replacements"), () => frm.events.fill(frm, "get_due_replacements"), get);
			}
			frm.add_custom_button(__("Add Item to Selected"), () => frm.events.add_item_dialog(frm), get);
			if (opening && (doc.items || []).length) {
				frm.add_custom_button(__("Set Issue Date"), () => frm.events.set_issue_date(frm), __("Actions"));
			}
			return;
		}
		if (doc.docstatus !== 1) return;

		if (doc.status === "Partly Failed") {
			frm.add_custom_button(__("Retry Failed Rows"), () =>
				frappe.xcall(`${BULK_METHOD}.retry_failed`, { name: doc.name }).then(() => frm.reload_doc())
			).addClass("btn-primary");
		}
		if ((doc.items || []).some((d) => d.created_assignment)) {
			frm.add_custom_button(
				__("Print All Acknowledgements"),
				() => frappe.xcall(`${BULK_METHOD}.print_acknowledgements`, { name: doc.name }).then((url) => window.open(url)),
				__("Actions")
			);
		}
		if (doc.material_request && frappe.model.can_create("Stock Entry")) {
			frm.add_custom_button(
				__("Issue PPE (Stock Entry)"),
				() =>
					frappe.model.open_mapped_doc({
						method: "upande_ppe.ppe_management.stock.make_ppe_issue",
						source_name: doc.material_request,
					}),
				__("Create")
			);
		}
	},

	// Opening entries: one date for the ticked rows, or for every row still without one
	set_issue_date(frm) {
		const ticked = frm.get_field("items").grid.get_selected();
		frappe.prompt(
			[
				{
					fieldtype: "HTML",
					options: `<div class="text-muted small">${
						ticked.length
							? __("Sets the date on the {0} ticked rows.", [ticked.length])
							: __("Sets the date on every row that has none yet. Tick rows first to set only those.")
					}</div>`,
				},
				{ fieldtype: "Date", fieldname: "issue_date", label: __("Issue Date"), reqd: 1 },
			],
			(v) => {
				let n = 0;
				(frm.doc.items || []).forEach((d) => {
					if (ticked.length ? ticked.includes(d.name) : !d.issue_date) {
						d.issue_date = v.issue_date;
						n += 1;
					}
				});
				frm.refresh_field("items");
				frm.dirty();
				frappe.show_alert({ message: __("Issue date set on {0} rows", [n]), indicator: "green" });
			},
			__("Set Issue Date"),
			__("Set")
		);
	},

	// "Choose Sizes" over the table: one picker for every employee's sized lines
	size_button(frm) {
		upande_ppe.sizes.add_button(frm, "items", { employee_field: "employee" });
	},

	fill(frm, method) {
		if (!frm.doc.company) return frappe.msgprint(__("Set the Company first."));
		frm.call({ doc: frm.doc, method, freeze: true }).then((r) => {
			frm.refresh_fields();
			frm.events.render_summary(frm);
			frm.events.size_button(frm);
			frm.dirty();
			frappe.show_alert({ message: __("{0} rows added", [r.message || 0]), indicator: r.message ? "green" : "orange" });
			const missing = upande_ppe.sizes.sized_rows(frm, "items", true).length;
			if (missing) {
				frappe.show_alert({
					message: __("{0} lines need a size not on record for the employee: use Choose Sizes", [missing]),
					indicator: "orange",
				}, 8);
			}
		});
	},

	add_item_dialog(frm) {
		const filters = { company: frm.doc.company, status: "Active" };
		["department", "designation", "branch", "gender"].forEach((f) => {
			if (frm.doc[f]) filters[f] = frm.doc[f];
		});
		const d = new frappe.ui.Dialog({
			title: __("Add Item to Selected Employees"),
			fields: [
				{
					fieldtype: "MultiSelectList",
					fieldname: "employees",
					label: __("Employees"),
					reqd: 1,
					get_data(txt) {
						return frappe.db.get_link_options("Employee", txt, filters);
					},
				},
				{
					fieldtype: "Link",
					fieldname: "item_code",
					label: __("Item"),
					options: "Item",
					reqd: 1,
					get_query: () => ({ query: "upande_ppe.ppe_management.utils.ppe_item_query", filters: { pick: 1 } }),
					description: __("A sized item takes each employee's size where it is on record; the rest are picked with Choose Sizes."),
				},
				{ fieldtype: "Float", fieldname: "qty", label: __("Qty"), default: 1, reqd: 1 },
				{
					fieldtype: "Autocomplete",
					fieldname: "replacement_reason",
					label: __("Replacement Reason"),
					options: upande_ppe.reason_options(),
					reqd: frm.doc.assignment_type === "Replacement" ? 1 : 0,
				},
			],
			primary_action_label: __("Add"),
			primary_action(values) {
				frm
					.call({ doc: frm.doc, method: "add_item_to_selected", args: values })
					.then(() => {
						d.hide();
						frm.refresh_fields();
						frm.events.render_summary(frm);
						frm.events.size_button(frm);
						frm.dirty();
					});
			},
		});
		d.show();
	},
});

frappe.ui.form.on("Bulk PPE Assignment Item", {
	item_code(frm, cdt, cdn) {
		if (frm.doc.docstatus !== 0) return;
		upande_ppe.sizes
			.on_item_change(frm, cdt, cdn, { employee_field: "employee" })
			?.then(() => frm.events.size_button(frm));
	},

	items_remove(frm) {
		frm.events.size_button(frm);
	},
});
