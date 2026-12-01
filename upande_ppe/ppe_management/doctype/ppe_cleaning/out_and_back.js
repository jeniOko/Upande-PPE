// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

// Helpers shared by PPE Cleaning and PPE Repair (included into both form scripts)

// Status tiles above the items table
upande_ppe.render_line_summary = (frm, colors, extra) => {
	const field = frm.get_field("summary_html");
	if (!field) return;
	const items = frm.doc.items || [];
	if (!items.length || frm.doc.docstatus === 0) {
		field.$wrapper.empty();
		return;
	}
	const counts = {};
	items.forEach((d) => (counts[d.line_status] = (counts[d.line_status] || 0) + 1));
	const tiles = Object.keys(colors)
		.filter((s) => counts[s])
		.map(
			(s) => `<div class="ppe-stat"><div class="ppe-stat-value">${counts[s]}</div>
				<div class="ppe-stat-label">${upande_ppe.pill(s, colors[s])}</div></div>`
		)
		.concat(
			(extra || []).map(
				(e) => `<div class="ppe-stat"><div class="ppe-stat-value">${e.value}</div>
					<div class="ppe-stat-label">${__(e.label)}</div></div>`
			)
		);
	field.$wrapper.html(`<div class="ppe-summary">${tiles.join("")}</div>`);
};

upande_ppe.set_line_status_formatter = (frm, colors) => {
	frm.get_field("items").grid.update_docfield_property("line_status", "formatter", (value) =>
		upande_ppe.pill(value, colors[value])
	);
};

upande_ppe.return_to_employee_dialog = (frm, method, waiting_status, after, opts = {}) => {
	const waiting = (frm.doc.items || []).filter((d) => d.line_status === waiting_status);
	const employees = [...new Set(waiting.map((d) => d.employee))];
	if (!employees.length) {
		frappe.msgprint(__("Nothing is waiting to go back to an employee."));
		return;
	}
	const label = (e) => {
		const row = waiting.find((d) => d.employee === e);
		return `${e}: ${row.employee_name || ""}`;
	};
	const conditions = ["No Defect", "Defect Noted"];
	const d = new frappe.ui.Dialog({
		title: __("Return to Employee"),
		size: "large",
		fields: [
			{
				fieldtype: "Select",
				fieldname: "employee",
				label: __("Employee"),
				options: employees.map((e) => ({ value: e, label: label(e) })),
				default: employees[0],
				reqd: 1,
				read_only: employees.length === 1,
				change: () => show_items(),
			},
			{ fieldtype: "HTML", fieldname: "items_html" },
			...(opts.extra_fields || []),
			{
				fieldtype: "HTML",
				options: upande_ppe.settings().enable_biometric_acknowledgement
					? `<div class="alert alert-info small">${__(
							"Ask the employee to punch on the biometric device first; the punch confirms receipt."
					  )}</div>`
					: "",
			},
		],
		primary_action_label: __("Return"),
		primary_action(v) {
			// Each item has its own condition, so a defect is recorded only on the item that has it
			const rows = [];
			let error = null;
			d.fields_dict.items_html.$wrapper.find("tr.ppe-return-row").each(function () {
				const condition = $(this).find("select.ppe-condition").val();
				const remarks = ($(this).find("input.ppe-defect").val() || "").trim();
				if (!condition) return; // left blank: stays here for now
				if (condition === "Defect Noted" && !remarks) {
					error = __("Describe the defect on {0}.", [$(this).attr("data-item")]);
				}
				rows.push({ name: $(this).attr("data-name"), return_condition: condition, return_remarks: remarks });
			});
			if (error) return frappe.msgprint(error);
			if (!rows.length) return frappe.msgprint(__("Set the condition of at least one item."));
			frappe
				.xcall(method, {
					name: frm.doc.name,
					employee: v.employee,
					rows,
					...(opts.args ? opts.args(v) : {}),
				})
				.then(() => {
					d.hide();
					frappe.show_alert({ message: __("Returned to {0}", [label(v.employee)]), indicator: "green" });
					after ? after() : frm.reload_doc();
				});
		},
	});
	const show_items = () => {
		const emp = d.get_value("employee");
		const rows = waiting.filter((r) => r.employee === emp);
		const options = ["", ...conditions]
			.map((c) => `<option value="${c}" ${c === "No Defect" ? "selected" : ""}>${c ? __(c) : __("Not now")}</option>`)
			.join("");
		d.fields_dict.items_html.$wrapper.html(`
			<div class="text-muted small mb-2">${__(
				"Check each item with the employee. Note a defect only on the item that has it; set Not now to keep an item back."
			)}</div>
			<table class="table table-sm table-bordered">
				<thead><tr><th>${__("Item")}</th><th>${__("Qty")}</th>
				<th>${__("Condition on Receipt (by the employee)")}</th><th>${__("Describe the Defect")}</th></tr></thead>
				<tbody>${rows
					.map(
						(r) => `<tr class="ppe-return-row" data-name="${r.name}"
							data-item="${frappe.utils.escape_html(r.item_name || r.item_code)}">
							<td>${frappe.utils.escape_html(r.item_name || r.item_code)}</td>
							<td>${flt(r.qty)}</td>
							<td style="min-width:160px"><select class="form-control input-xs ppe-condition">${options}</select></td>
							<td style="min-width:200px"><input type="text" class="form-control input-xs ppe-defect"
								placeholder="${__("Only if Defect Noted")}"></td>
						</tr>`
					)
					.join("")}</tbody>
			</table>`);
	};
	d.show();
	show_items();
};

