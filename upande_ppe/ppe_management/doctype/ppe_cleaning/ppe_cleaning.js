// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

{% include "upande_ppe/ppe_management/doctype/ppe_cleaning/out_and_back.js" %}

const CLEANING_METHOD = "upande_ppe.ppe_management.doctype.ppe_cleaning.ppe_cleaning";

upande_ppe.CLEANING_LINE_COLORS = {
	Collected: "orange",
	"Cleaning in Progress": "blue",
	Cleaned: "cyan",
	Returned: "green",
	"Withdrawn – Unfit": "red",
	"Sent for Repair": "purple",
};

frappe.ui.form.on("PPE Cleaning", {
	setup(frm) {
		frm.set_query("cleaner", () => ({ filters: { status: "Active", company: frm.doc.company } }));
		frm.set_query("item_code", upande_ppe.ppe_item_filter_query);
		frm.set_query("purchase_invoice", () => ({
			filters: { supplier: frm.doc.service_provider, company: frm.doc.company, docstatus: 1 },
		}));
		upande_ppe.set_line_status_formatter(frm, upande_ppe.CLEANING_LINE_COLORS);
	},

	refresh(frm) {
		if (!upande_ppe.settings().enable_ppe_cleaning) {
			frm.set_intro(__("PPE Cleaning is switched off in PPE Settings."), "red");
		}
		frm.events.render_summary(frm);
		frm.events.add_buttons(frm);
	},

	get_employees(frm) {
		if (!frm.doc.company) return frappe.msgprint(__("Set the Company first."));
		frm.call("get_employees").then((r) => {
			frm.refresh_field("items");
			frm.dirty();
			frappe.show_alert({ message: __("{0} holdings added", [r.message || 0]), indicator: "green" });
		});
	},

	render_summary(frm) {
		const items = frm.doc.items || [];
		upande_ppe.render_line_summary(frm, upande_ppe.CLEANING_LINE_COLORS, [
			{ label: "Defects at Receipt", value: items.filter((d) => d.received_condition === "Defect Noted").length },
			{
				label: "Arose During Cleaning",
				value: items.filter((d) => d.defect_responsibility === "Arose During Cleaning").length,
			},
		]);
	},

	add_buttons(frm) {
		if (frm.doc.docstatus !== 1) return;
		const items = frm.doc.items || [];
		const has = (s) => items.some((d) => d.line_status === s);

		if (has("Collected")) {
			frm.add_custom_button(__("Receive for Cleaning"), () => frm.events.receive(frm)).addClass("btn-primary");
		}
		if (has("Cleaning in Progress")) {
			frm.add_custom_button(__("Mark Cleaned"), () => frm.events.mark_cleaned(frm)).addClass("btn-primary");
		}
		if (has("Cleaned")) {
			frm.add_custom_button(__("Return to Employee"), () =>
				upande_ppe.return_to_employee_dialog(frm, `${CLEANING_METHOD}.return_to_employee`, "Cleaned")
			).addClass("btn-primary");
		}
		const defects = items.filter(
			(d) =>
				[d.received_condition, d.return_condition].includes("Defect Noted") &&
				!["Withdrawn – Unfit", "Sent for Repair"].includes(d.line_status) &&
				!d.ppe_repair
		);
		if (defects.length && upande_ppe.settings().enable_ppe_repair) {
			frm.add_custom_button(__("Send for Repair"), () => frm.events.send_for_repair(frm, defects), __("Actions"));
		}
		if (defects.length) {
			frm.add_custom_button(__("Open Inspection"), () => frm.events.open_inspection(frm, defects), __("Actions"));
		}
	},

	receive(frm) {
		upande_ppe.outcome_dialog({
			title: __("Receive for Cleaning"),
			rows: (frm.doc.items || []).filter((d) => d.line_status === "Collected"),
			columns: [
				{ fieldname: "employee_name", label: "Employee" },
				{ fieldname: "item_name", label: "Item" },
				{ fieldname: "bag_tag_no", label: "Bag / Tag" },
			],
			outcome_label: "Received Condition",
			outcomes: ["No Defect", "Defect Noted"],
			require_remark_for: ["Defect Noted"],
			remark_label: "Defect",
			extra_fields: [
				{
					fieldtype: "HTML",
					options: `<div class="alert alert-warning small">${__(
						"Record every defect now: anything noted here existed before cleaning. Every row needs a condition."
					)}</div>`,
				},
			],
			primary_label: __("Receive"),
			action(out) {
				frappe
					.xcall(`${CLEANING_METHOD}.receive_for_cleaning`, {
						name: frm.doc.name,
						rows: out.map((r) => ({ name: r.name, received_condition: r.outcome, received_remarks: r.remarks })),
					})
					.then(() => frm.reload_doc());
			},
		});
	},

	mark_cleaned(frm) {
		upande_ppe.outcome_dialog({
			title: __("Mark Cleaned"),
			rows: (frm.doc.items || [])
				.filter((d) => d.line_status === "Cleaning in Progress")
				.map((d) => Object.assign({}, d, { default_outcome: "Cleaned" })),
			columns: [
				{ fieldname: "employee_name", label: "Employee" },
				{ fieldname: "item_name", label: "Item" },
				{ fieldname: "received_condition", label: "At Receipt" },
			],
			outcomes: ["Cleaned", "Withdrawn – Unfit"],
			require_remark_for: ["Withdrawn – Unfit"],
			extra_fields: [
				{
					fieldtype: "HTML",
					options: `<div class="text-muted small">${__(
						"Withdrawn – Unfit drafts a replacement and an inspection for that item."
					)}</div>`,
				},
			],
			action(out) {
				frappe
					.xcall(`${CLEANING_METHOD}.mark_cleaned`, {
						name: frm.doc.name,
						rows: out.map((r) => ({ name: r.name, outcome: r.outcome, remarks: r.remarks })),
					})
					.then(() => frm.reload_doc());
			},
		});
	},

	send_for_repair(frm, rows) {
		upande_ppe.pick_rows({
			title: __("Send for Repair"),
			rows,
			columns: [
				{ fieldname: "employee_name", label: "Employee" },
				{ fieldname: "item_name", label: "Item" },
				{ fieldname: "received_remarks", label: "Defect at Receipt" },
				{ fieldname: "return_remarks", label: "Defect at Return" },
			],
			primary_label: __("Create PPE Repairs"),
			action(picked) {
				frappe
					.xcall(`${CLEANING_METHOD}.send_for_repair`, { name: frm.doc.name, rows: picked.map((r) => r.name) })
					.then((repairs) => {
						// One repair per employee
						if (repairs.length === 1) return frappe.set_route("Form", "PPE Repair", repairs[0]);
						frm.reload_doc();
						frappe.msgprint({
							title: __("PPE Repairs Created"),
							indicator: "green",
							message: __("One draft per employee:") + "<br>" + repairs.map((r) => frappe.utils.get_form_link("PPE Repair", r, true)).join("<br>"),
						});
					});
			},
		});
	},

	open_inspection(frm, rows) {
		upande_ppe.pick_rows({
			title: __("Open Inspection"),
			rows,
			columns: [
				{ fieldname: "employee_name", label: "Employee" },
				{ fieldname: "item_name", label: "Item" },
				{ fieldname: "defect_responsibility", label: "Responsibility" },
			],
			primary_label: __("Open"),
			action(picked) {
				frappe
					.xcall(`${CLEANING_METHOD}.create_inspection`, { name: frm.doc.name, row: picked[0].name })
					.then((insp) => frappe.set_route("Form", "PPE Inspection", insp));
			},
		});
	},
});
