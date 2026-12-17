// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

{% include "upande_ppe/ppe_management/doctype/ppe_cleaning/out_and_back.js" %}
{% include "upande_ppe/ppe_management/doctype/ppe_repair/repair_service.js" %}

const REPAIR_METHOD = "upande_ppe.ppe_management.doctype.ppe_repair.ppe_repair";

upande_ppe.REPAIR_LINE_COLORS = {
	"Sent for Repair": "orange",
	"In Repair": "blue",
	Repaired: "cyan",
	"Beyond Repair": "red",
	Returned: "green",
};

// Holdings that can go for repair (as REPAIRABLE_STATUSES on the server)
const REPAIRABLE = ["In Use", "In Cleaning", "Due for Replacement"];

frappe.ui.form.on("PPE Repair", {
	// Accounting Dimensions: company defaults and filters, as on ERPNext's own forms
	setup_dimensions(frm) {
		erpnext.accounts?.dimensions?.setup_dimension_filters(frm, frm.doctype);
	},

	company(frm) {
		erpnext.accounts?.dimensions?.update_dimension(frm, frm.doctype);
	},

	setup(frm) {
		frm.set_query("employee", () => ({ filters: { status: "Active", ...(frm.doc.company ? { company: frm.doc.company } : {}) } }));
		frm.set_query("repairer", () => ({ filters: { status: "Active", company: frm.doc.company } }));
		frm.set_query("warehouse", "materials", () => ({ filters: { company: frm.doc.company, is_group: 0 } }));
		frm.set_query("purchase_invoice", () => ({
			filters: { supplier: frm.doc.service_provider, company: frm.doc.company, docstatus: 1 },
		}));
		upande_ppe.set_line_status_formatter(frm, upande_ppe.REPAIR_LINE_COLORS);
		// A line is added as on any form: the Item lists only PPE the employee holds and can send
		frm.set_query(
			"item_code",
			"items",
			upande_ppe.held_items.query(frm, { employee: () => frm.doc.employee, statuses: REPAIRABLE, table: "items" })
		);
	},

	onload(frm) {
		frm.events.setup_dimensions(frm);
		upande_ppe.setup_reason_field(frm, "reason", "items");
	},

	refresh(frm) {
		upande_ppe.setup_reason_field(frm, "reason", "items");
		if (!upande_ppe.settings().enable_ppe_repair) {
			frm.set_intro(__("PPE Repair is switched off in PPE Settings."), "red");
		}
		frm.events.render_summary(frm);
		frm.events.add_buttons(frm);
		upande_ppe.charges.refresh(frm);
		upande_ppe.render_activity(frm);
		if (frm.doc.docstatus === 0) {
			frm.add_custom_button(__("Employee's PPE"), () => frm.events.add_ppe(frm), __("Get Items From"));
		}
	},

	employee(frm) {
		// Every line is the employee's own PPE
		if ((frm.doc.items || []).length) {
			frm.clear_table("items");
			frm.refresh_field("items");
			frappe.show_alert({ message: __("Items cleared for the new employee"), indicator: "orange" });
		}
	},

	// Get Items From > Employee's PPE: everything they hold that can go for repair, to tick
	add_ppe(frm) {
		if (!frm.doc.employee) return frappe.msgprint(__("Pick the Employee first."));
		frappe
			.xcall(`${REPAIR_METHOD}.get_repairable_holdings`, {
				employee: frm.doc.employee,
				company: frm.doc.company,
				exclude_parent: frm.is_new() ? null : frm.doc.name,
			})
			.then((holdings) => {
				const listed = new Set((frm.doc.items || []).map((r) => r.ppe_assignment_item));
				upande_ppe.pick_rows({
					title: __("Get Items From {0}'s PPE", [frm.doc.employee_name || frm.doc.employee]),
					rows: holdings.filter((h) => !listed.has(h.ppe_assignment_item)),
					empty_message: __("The employee has no PPE that can go for repair, or it is already on a repair."),
					columns: [
						{ fieldname: "item_code", label: "Item", format: (v, r) => frappe.utils.escape_html(upande_ppe.item_label(v, r.item_name)) },
						{ fieldname: "qty", label: "Qty" },
						{ fieldname: "ppe_assignment", label: "PPE Assignment" },
						{ fieldname: "issue_date", label: "Issued", format: (v) => (v ? frappe.datetime.str_to_user(v) : "") },
						{ fieldname: "holding_status", label: "Status", format: (v) => upande_ppe.holding_pill(v) },
					],
					primary_label: __("Get Items"),
					action(picked) {
						upande_ppe.drop_blank_rows(frm, "items", "item_code");
						picked.forEach((h) => {
							const row = frm.add_child("items");
							Object.assign(row, frm.events.holding_values(frm, h));
							row.__from_holding = h.item_code;
						});
						frm.refresh_field("items");
						frm.dirty();
						frappe.show_alert({ message: __("{0} items added", [picked.length]), indicator: "green" });
					},
				});
			});
	},

	holding_values(frm, h) {
		return {
			item_code: h.item_code,
			item_name: h.item_name,
			employee: frm.doc.employee,
			employee_name: frm.doc.employee_name,
			ppe_assignment: h.ppe_assignment,
			ppe_assignment_item: h.ppe_assignment_item,
			qty: h.qty,
		};
	},

	render_summary(frm) {
		const doc = frm.doc;
		const extra = [];
		if (doc.repair_completed) {
			extra.push({ label: "Repair Cost", value: format_currency(doc.total_repair_cost, doc.currency) });
		}
		extra.push({
			label: "Extra Damage at Receipt",
			value: (doc.items || []).filter((d) => d.received_condition === "Extra Damage Noted").length,
		});
		upande_ppe.render_line_summary(frm, upande_ppe.REPAIR_LINE_COLORS, extra);
	},

	add_buttons(frm) {
		const doc = frm.doc;
		if (doc.docstatus !== 1) return;
		const items = doc.items || [];
		const has = (s) => items.some((d) => d.line_status === s);

		if (has("Sent for Repair")) {
			frm.add_custom_button(__("Receive for Repair"), () => frm.events.receive(frm)).addClass("btn-primary");
		}
		if (!doc.repair_completed && items.some((d) => ["In Repair", "Repaired"].includes(d.line_status))) {
			frm.add_custom_button(__("Record Outcome"), () => frm.events.set_outcome(frm), __("Actions"));
		}
		if (!doc.repair_completed && items.length && items.every((d) => d.repair_outcome)) {
			frm.add_custom_button(__("Complete Repair"), () =>
				frappe.confirm(
					__("Issue the materials used, work out the repair cost and share it across the repaired items?"),
					() => frappe.xcall(`${REPAIR_METHOD}.complete_repair`, { name: doc.name }).then(() => frm.reload_doc())
				)
			).addClass("btn-primary");
		}
		if (doc.repair_completed && has("Repaired")) {
			frm.add_custom_button(__("Return to Employee"), () => frm.events.return_to_employee(frm)).addClass(
				"btn-primary"
			);
		}
		if (!doc.repair_completed) {
			frm.add_custom_button(__("Material Request"), () => frm.events.material_request(frm), __("Create"));
			if (doc.repaired_by === "External Service" && !doc.service_request) {
				frm.add_custom_button(
					__("Repair Service Request"),
					() => upande_ppe.request_repair_service([doc.name], () => frm.reload_doc()),
					__("Create")
				);
			}
		}
		const away = items.filter((d) => !["Returned", "Beyond Repair"].includes(d.line_status));
		if (away.length) {
			frm.add_custom_button(__("Temporary Cover"), () => frm.events.temporary_cover(frm, away), __("Create"));
		}
	},

	return_to_employee(frm) {
		frappe.xcall(`${REPAIR_METHOD}.get_open_covers`, { name: frm.doc.name }).then((covers) => {
			const covered = [...new Set(covers.map((c) => c.employee))];
			upande_ppe.return_to_employee_dialog(frm, `${REPAIR_METHOD}.return_to_employee`, "Repaired", null, {
				extra_fields: covered.length
					? [
							{
								fieldtype: "Select",
								fieldname: "cover_action",
								label: __("Temporary Cover"),
								options: [
									{ value: "Return Cover", label: __("Collect it back to the store") },
									{ value: "Keep Cover", label: __("Employee keeps it (becomes an Additional Issue)") },
									{ value: "", label: __("Decide later, on the cover") },
								],
								default: "Return Cover",
								depends_on: `eval:${JSON.stringify(covered)}.includes(doc.employee)`,
								description: __("This employee has a temporary cover from this repair."),
							},
					  ]
					: [],
				args: (v) => ({ cover_action: covered.includes(v.employee) ? v.cover_action : null }),
			});
		});
	},

	material_request(frm) {
		const service_item = upande_ppe.settings().repair_service_item;
		const d = new frappe.ui.Dialog({
			title: __("Material Request for Repair"),
			size: "large",
			fields: [
				{
					fieldtype: "Select",
					fieldname: "purpose",
					label: __("Purpose"),
					options: [
						{ value: "Material Issue", label: __("Issue from Store") },
						{ value: "Purchase", label: __("Purchase (materials or repair service)") },
					],
					default: frm.doc.repaired_by === "External Service" ? "Purchase" : "Material Issue",
					reqd: 1,
					change: () => load(),
				},
				{ fieldtype: "Column Break" },
				{
					fieldtype: "Date",
					fieldname: "schedule_date",
					label: __("Required By"),
					default: frm.doc.expected_return_date || frappe.datetime.get_today(),
				},
				{ fieldtype: "Section Break" },
				{
					fieldtype: "Table",
					fieldname: "items",
					label: __("Items"),
					cannot_add_rows: false,
					in_place_edit: true,
					data: [],
					fields: [
						{ fieldtype: "Link", fieldname: "item_code", label: __("Item"), options: "Item", in_list_view: 1, reqd: 1, columns: 4 },
						{ fieldtype: "Float", fieldname: "qty", label: __("Qty"), in_list_view: 1, reqd: 1, columns: 1 },
						{
							fieldtype: "Link",
							fieldname: "warehouse",
							label: __("Warehouse"),
							options: "Warehouse",
							in_list_view: 1,
							columns: 3,
							get_query: () => ({ filters: { company: frm.doc.company, is_group: 0 } }),
						},
						{ fieldtype: "Currency", fieldname: "rate", label: __("Rate"), in_list_view: 1, columns: 2 },
					],
				},
				{
					fieldtype: "HTML",
					options: `<div class="text-muted small">${
						service_item
							? __("Purchase adds the Repair Service Item for external repairs. The request is saved as a draft for you to check and submit.")
							: __("Set a Repair Service Item in PPE Settings to add external repair services automatically. The request is saved as a draft for you to check and submit.")
					}</div>`,
				},
			],
			primary_action_label: __("Create Draft"),
			primary_action(v) {
				frappe
					.xcall(`${REPAIR_METHOD}.make_material_request`, {
						name: frm.doc.name,
						purpose: v.purpose,
						items: v.items || [],
						schedule_date: v.schedule_date,
					})
					.then((mr) => {
						d.hide();
						frappe.set_route("Form", "Material Request", mr);
					});
			},
		});
		const load = () =>
			frappe
				.xcall(`${REPAIR_METHOD}.get_request_lines`, { name: frm.doc.name, purpose: d.get_value("purpose") })
				.then((lines) => {
					d.fields_dict.items.df.data = lines;
					d.fields_dict.items.grid.refresh();
				});
		d.show();
		load();
	},

	receive(frm) {
		upande_ppe.outcome_dialog({
			title: __("Receive for Repair"),
			rows: (frm.doc.items || []).filter((d) => d.line_status === "Sent for Repair"),
			columns: [
				{ fieldname: "item_name", label: "Item" },
				{ fieldname: "fault_description", label: "Fault Described" },
			],
			outcome_label: "Fault",
			outcomes: ["As Described", "Extra Damage Noted"],
			require_remark_for: ["Extra Damage Noted"],
			remark_label: "Extra Damage",
			extra_fields: [
				{
					fieldtype: "HTML",
					options: `<div class="alert alert-warning small">${__(
						"Confirm each fault or note extra damage now: anything recorded here existed before the repair."
					)}</div>`,
				},
			],
			primary_label: __("Receive"),
			action(out) {
				frappe
					.xcall(`${REPAIR_METHOD}.receive_for_repair`, {
						name: frm.doc.name,
						rows: out.map((r) => ({ name: r.name, received_condition: r.outcome, received_remarks: r.remarks })),
					})
					.then(() => frm.reload_doc());
			},
		});
	},

	set_outcome(frm) {
		upande_ppe.outcome_dialog({
			title: __("Record Repair Outcome"),
			rows: (frm.doc.items || []).filter((d) => ["In Repair", "Repaired"].includes(d.line_status)),
			columns: [
				{ fieldname: "item_name", label: "Item" },
				{ fieldname: "fault_description", label: "Fault" },
			],
			outcomes: ["Repaired", "Beyond Repair"],
			require_remark_for: ["Beyond Repair"],
			remark_label: "Repair Remarks",
			extra_fields: [
				{
					fieldtype: "Int",
					fieldname: "extend_expiry_days",
					label: __("Extend Expiry (Days) for Repaired Items"),
					default: 0,
					description: __("Moves the expiry date and pending inspections out when the item goes back."),
				},
				{
					fieldtype: "HTML",
					options: `<div class="text-muted small">${__(
						"Beyond Repair closes the row, drafts a replacement and marks the item for disposal."
					)}</div>`,
				},
			],
			action(out, values) {
				frappe
					.xcall(`${REPAIR_METHOD}.set_outcome`, {
						name: frm.doc.name,
						rows: out.map((r) => ({
							name: r.name,
							repair_outcome: r.outcome,
							repair_remarks: r.remarks,
							extend_expiry_days: r.outcome === "Repaired" ? cint(values.extend_expiry_days) : 0,
						})),
					})
					.then(() => frm.reload_doc());
			},
		});
	},

	temporary_cover(frm, rows) {
		upande_ppe.pick_rows({
			title: __("Temporary Cover"),
			rows,
			columns: [
				{ fieldname: "item_name", label: "Item" },
				{ fieldname: "qty", label: "Qty" },
			],
			primary_label: __("Draft Temporary Cover"),
			action(picked) {
				frappe.model.with_doctype("PPE Assignment", () => {
					const doc = frappe.model.get_new_doc("PPE Assignment");
					doc.employee = frm.doc.employee;
					doc.company = frm.doc.company;
					doc.assignment_type = "Temporary Cover";
					doc.cover_for = "Employee";
					// Back when the employee's own item is back from repair
					doc.cover_return_date = frm.doc.expected_return_date || frappe.datetime.add_days(frappe.datetime.get_today(), 7);
					doc.source_doctype = "PPE Repair";
					doc.source_name = frm.doc.name;
					doc.remarks = __("Temporary cover while {0} is in repair ({1})", [
						picked.map((r) => r.item_name || r.item_code).join(", "),
						frm.doc.name,
					]);
					picked.forEach((r) => {
						const child = frappe.model.add_child(doc, "PPE Assignment Item", "items");
						Object.assign(child, {
							item_code: r.item_code,
							item_name: r.item_name,
							qty: r.qty || 1,
							covers: r.ppe_assignment_item,
						});
					});
					frappe.set_route("Form", "PPE Assignment", doc.name);
				});
			},
		});
	},
});

frappe.ui.form.on("PPE Repair Item", {
	items_add(frm) {
		if (!frm.doc.employee) frappe.show_alert({ message: __("Pick the Employee first."), indicator: "orange" });
	},

	// The item picked on the line: which of the employee's holdings it is
	item_code(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (!row.item_code) {
			Object.assign(row, { ppe_assignment: "", ppe_assignment_item: "" });
			return frm.refresh_field("items");
		}
		if (row.__from_holding === row.item_code) return;
		if (!frm.doc.employee) {
			frappe.show_alert({ message: __("Pick the Employee first."), indicator: "orange" });
			return frappe.model.set_value(cdt, cdn, "item_code", "");
		}
		const others = (frm.doc.items || []).filter((d) => d.name !== cdn).map((d) => d.ppe_assignment_item).filter(Boolean);
		upande_ppe.held_items
			.pick({ frm, employee: frm.doc.employee, employee_name: frm.doc.employee_name, item_code: row.item_code, statuses: REPAIRABLE, exclude: others })
			.then((h) => {
				if (!h) return frappe.model.set_value(cdt, cdn, "item_code", "");
				row.__from_holding = h.item_code;
				Object.assign(row, frm.events.holding_values(frm, h));
				frm.refresh_field("items");
			});
	},

	reason(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		const reason = upande_ppe.get_reason(row.reason);
		if (reason) frappe.model.set_value(cdt, cdn, "applicable_to_cost_recovery", reason.applicable_to_cost_recovery);
	},

	applicable_to_cost_recovery(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		const reason = upande_ppe.get_reason(row.reason);
		if (row.applicable_to_cost_recovery && !(reason && reason.applicable_to_cost_recovery)) {
			frappe.model.set_value(cdt, cdn, "applicable_to_cost_recovery", 0);
			frappe.show_alert({ message: __("This reason is not applicable to cost recovery."), indicator: "orange" });
		}
	},
});
