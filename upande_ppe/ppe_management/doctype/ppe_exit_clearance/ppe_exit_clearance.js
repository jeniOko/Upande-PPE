// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

const EXIT_METHOD = "upande_ppe.ppe_management.doctype.ppe_exit_clearance.ppe_exit_clearance";

const OUTCOME_COLORS = {
	"Return to Store": "blue",
	"Send for Disposal": "purple",
	"Not Returned": "red",
	"Written Off": "gray",
};
const LOCATION_COLORS = { Employee: "green", Cleaning: "cyan", Repair: "purple" };

frappe.ui.form.on("PPE Exit Clearance", {
	setup(frm) {
		frm.set_query("employee", () => ({ filters: { company: frm.doc.company || undefined } }));
		frm.set_query("received_by", () => ({ filters: { status: "Active", company: frm.doc.company } }));
		const grid = frm.get_field("items").grid;
		grid.get_docfield("return_outcome").formatter = (v) => upande_ppe.pill(v, OUTCOME_COLORS[v]);
		grid.get_docfield("current_location").formatter = (v) => upande_ppe.pill(v, LOCATION_COLORS[v]);
	},

	refresh(frm) {
		frm.events.render_summary(frm);
		frm.events.add_buttons(frm);
		upande_ppe.charges.refresh(frm);
		upande_ppe.render_activity(frm);

		const away = (frm.doc.items || []).filter((d) => !d.processed_on && d.current_location !== "Employee");
		if (frm.doc.docstatus === 1 && away.length) {
			frm.set_intro(
				__("{0} items are still with the cleaner or repairer. Collect them from there.", [away.length]),
				"orange"
			);
		}
	},

	render_summary(frm) {
		const field = frm.get_field("summary_html");
		const items = frm.doc.items || [];
		if (!items.length) {
			field.$wrapper.html(
				`<div class="text-muted small">${__("The employee holds no PPE. Submit to clear.")}</div>`
			);
			return;
		}
		const count = (fn) => items.filter(fn).length;
		const tiles = [
			[__("Items"), items.length],
			[__("Open"), count((d) => !d.processed_on)],
			[__("Returned"), count((d) => d.processed_on && ["Return to Store", "Send for Disposal"].includes(d.return_outcome))],
			[__("Partly Returned"), count((d) => !d.processed_on && flt(d.returned_qty) > 0)],
			[__("Not Returned"), count((d) => d.return_outcome === "Not Returned")],
			[__("Written Off"), count((d) => d.return_outcome === "Written Off")],
			[__("Amount to Recover"), format_currency(frm.doc.amount_to_recover || 0, frm.doc.currency)],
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
		if (doc.docstatus === 0 && !frm.is_new()) {
			frm.add_custom_button(__("Refresh Items"), () =>
				frappe.xcall(`${EXIT_METHOD}.refresh_items`, { name: doc.name }).then(() => frm.reload_doc())
			);
		}
		if (doc.docstatus !== 1) return;

		frm.add_custom_button(__("Print Clearance Form"), () => upande_ppe.open_print(frm, "PPE Clearance Form"), __("Actions"));
		frm.add_custom_button(__("Email Clearance Form"), () => upande_ppe.email_form(frm, "PPE Clearance Form"), __("Actions"));

		// Status menu, as on a Purchase Order
		const st = __("Status");
		const method = `${EXIT_METHOD}.update_clearance_status`;
		if (doc.status === "Closed") {
			frm.add_custom_button(__("Re-open"), () => upande_ppe.status_action(frm, method, "Re-open"), st);
			return;
		}
		const open = (doc.items || []).filter((d) => !d.processed_on);
		if (doc.status !== "Cleared") {
			if (doc.on_hold) frm.add_custom_button(__("Resume"), () => upande_ppe.status_action(frm, method, "Resume"), st);
			else frm.add_custom_button(__("Hold"), () => upande_ppe.status_action(frm, method, "Hold", true), st);
			frm.add_custom_button(__("Close"), () => frm.events.close_clearance(frm, open), st);
		}
		if (doc.on_hold) {
			frm.set_intro(__("On hold: {0}. Resume it to receive returns.", [frappe.utils.escape_html(doc.hold_reason || "")]), "orange");
			return;
		}
		// Not Returned items can still be brought back until their charge is decided
		const decided = ["Approved", "Partly Recovered", "Recovered", "Waived"].includes(doc.charge_status);
		const receivable = (doc.items || []).filter(
			(d) => !d.processed_on || (d.return_outcome === "Not Returned" && !decided)
		);
		if (receivable.length) {
			frm.add_custom_button(__("Receive Returned PPE"), () => frm.events.receive_returned(frm, receivable)).addClass(
				"btn-primary"
			);
		}
		if (open.length) {
			const waiting = cint(upande_ppe.settings().exit_return_waiting_period || 0);
			const from = doc.relieving_date && frappe.datetime.add_days(doc.relieving_date, waiting);
			if (from && frappe.datetime.get_diff(frappe.datetime.get_today(), from) >= 0) {
				frm.add_custom_button(__("Mark Open Rows Not Returned"), () =>
					frappe.confirm(
						__("Set the {0} open rows to Not Returned? They can still be written off or recovered.", [open.length]),
						() =>
							frappe
								.xcall(`${EXIT_METHOD}.mark_open_not_returned`, { name: doc.name })
								.then(() => frm.reload_doc())
					),
					__("Actions")
				);
			}
		}

		const not_returned = (doc.items || []).filter((d) => d.return_outcome === "Not Returned");
		if (not_returned.length && upande_ppe.settings().is_charge_approver) {
			frm.add_custom_button(__("Write Off Item"), () => frm.events.write_off(frm, not_returned), __("Actions"));
		}
	},

	// One receipt of what the employee brought back now; they can bring the rest later
	receive_returned(frm, rows) {
		const approver = upande_ppe.settings().is_charge_approver;
		const out = (d) => flt(d.qty) - flt(d.returned_qty);
		const d = new frappe.ui.Dialog({
			title: __("Receive Returned PPE"),
			size: "extra-large",
			fields: [
				{
					fieldtype: "HTML",
					options: `<div class="text-muted small">${__(
						"Set what happens to each item brought back now. A smaller quantity is a part return; the rest stays open for another receipt. Leave Outcome blank to skip an item. Serial Nos: when only some of an item's numbered units come back, say which."
					)}</div>`,
				},
				{
					fieldtype: "Table",
					fieldname: "items",
					cannot_add_rows: true,
					cannot_delete_rows: true,
					in_place_edit: true,
					data: rows.map((r) => ({
						name: r.name,
						item_name: r.serial_nos ? `${r.item_name} (${r.serial_nos.split("\n").join(", ")})` : r.item_name,
						still_out: out(r),
						qty: out(r),
						status: r.return_outcome === "Not Returned" ? __("Not Returned") : r.current_location,
						outcome: "",
						remarks: "",
					})),
					fields: [
						{ fieldtype: "Data", fieldname: "item_name", label: __("Item"), read_only: 1, in_list_view: 1, columns: 2 },
						{ fieldtype: "Data", fieldname: "status", label: __("Now"), read_only: 1, in_list_view: 1, columns: 1 },
						{ fieldtype: "Float", fieldname: "still_out", label: __("Still Out"), read_only: 1, in_list_view: 1, columns: 1 },
						{ fieldtype: "Float", fieldname: "qty", label: __("Qty Now"), in_list_view: 1, columns: 1 },
						{
							fieldtype: "Select",
							fieldname: "outcome",
							label: __("Outcome"),
							options: ["", "Return to Store", "Send for Disposal", "Not Returned", ...(approver ? ["Written Off"] : [])],
							in_list_view: 1,
							columns: 2,
						},
						{ fieldtype: "Data", fieldname: "serial_nos", label: __("Serial Nos"), in_list_view: 1, columns: 1 },
						{ fieldtype: "Data", fieldname: "remarks", label: __("Condition / Reason"), in_list_view: 1, columns: 2 },
						{ fieldtype: "Data", fieldname: "name", hidden: 1 },
					],
				},
			],
			primary_action_label: __("Confirm"),
			primary_action(values) {
				const picked = (values.items || []).filter((r) => r.outcome);
				if (!picked.length) return frappe.msgprint(__("Set an Outcome on at least one item."));
				const bad = picked.find(
					(r) => ["Return to Store", "Send for Disposal"].includes(r.outcome) && (flt(r.qty) <= 0 || flt(r.qty) > flt(r.still_out))
				);
				if (bad) return frappe.msgprint(__("{0}: receive between 1 and {1}.", [bad.item_name, bad.still_out]));
				const no_reason = picked.find((r) => r.outcome === "Written Off" && !r.remarks);
				if (no_reason) return frappe.msgprint(__("{0}: give the reason for the write-off.", [no_reason.item_name]));
				frappe
					.xcall(`${EXIT_METHOD}.receive_returned_ppe`, {
						name: frm.doc.name,
						rows: picked.map((r) => ({ name: r.name, outcome: r.outcome, qty: r.qty, remarks: r.remarks, serial_nos: r.serial_nos || null })),
					})
					.then(() => {
						d.hide();
						frappe.show_alert({ message: __("Returns recorded"), indicator: "green" });
						frm.reload_doc();
					});
			},
		});
		d.show();
	},

	close_clearance(frm, open) {
		frappe.prompt(
			[
				{
					fieldtype: "HTML",
					options: `<div class="text-muted small">${
						open.length
							? __("{0} items are still open; they will be marked Not Returned.", [open.length])
							: ""
					} ${__(
						"Close when the employee will not bring the rest back or pay for it. Any cost recovery stays as it is, and the Separation's PPE activity is completed with a note of what is outstanding."
					)}</div>`,
				},
				{ fieldtype: "Small Text", fieldname: "reason", label: __("Reason"), reqd: 1 },
			],
			(v) =>
				frappe
					.xcall(`${EXIT_METHOD}.close_clearance`, { name: frm.doc.name, reason: v.reason })
					.then(() => frm.reload_doc()),
			__("Close Clearance"),
			__("Close")
		);
	},

	write_off(frm, rows) {
		upande_ppe.pick_rows({
			title: __("Write Off Which Item?"),
			rows,
			columns: [
				{ fieldname: "item_name", label: "Item" },
				{ fieldname: "qty", label: "Qty" },
				{ fieldname: "remaining_value", label: "Remaining Value", format: (v) => format_currency(v, frm.doc.currency) },
			],
			extra_fields: [
				{ fieldtype: "Small Text", fieldname: "reason", label: __("Reason for Write-off"), reqd: 1 },
			],
			primary_label: __("Write Off"),
			action(picked, values) {
				let chain = Promise.resolve();
				picked.forEach((row) => {
					chain = chain.then(() =>
						frappe.xcall(`${EXIT_METHOD}.write_off`, {
							name: frm.doc.name,
							row_name: row.name,
							reason: values.reason,
						})
					);
				});
				chain.then(() => frm.reload_doc());
			},
		});
	},
});
