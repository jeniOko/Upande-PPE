// Shared helpers for every PPE form: settings, holding pills, reason picker,
// item queries, the activity timeline and the cost-recovery action bar.

frappe.provide("upande_ppe");

upande_ppe.settings = () => frappe.boot.ppe || {};

// The forms' own buttons say what to do next, so Frappe's "Submit this document to confirm"
// banner on saved drafts is just noise
upande_ppe.SUBMITTABLE = [
	"PPE Assignment",
	"Bulk PPE Assignment",
	"PPE Inspection",
	"PPE Cleaning",
	"PPE Repair",
	"PPE Disposal",
	"PPE Exit Clearance",
];
// Cancelling a PPE document undoes what it posted on the server (its stock entries, unpaid
// recovery); documents that are shared, downstream or only history never block it. So Frappe's
// "Cancel All" dialog must not try to cancel them first.
upande_ppe.CANCEL_IGNORED = [
	"PPE Audit Log",
	"Stock Entry",
	"Material Request",
	"Additional Salary",
	"Journal Entry",
	"Payment Entry",
	"Full and Final Statement",
	"Purchase Order",
	"Purchase Receipt",
	"Purchase Invoice",
	"Employee Separation",
	"Employee Onboarding",
	...upande_ppe.SUBMITTABLE,
];
upande_ppe.SUBMITTABLE.forEach((doctype) =>
	frappe.ui.form.on(doctype, {
		setup(frm) {
			frm.show_submit_message = () => {};
			frm.ignore_doctypes_on_cancel_all = upande_ppe.CANCEL_IGNORED;
		},
	})
);

upande_ppe.HOLDING_COLORS = {
	"In Use": "green",
	"In Cleaning": "cyan",
	"In Repair": "purple",
	"Due for Replacement": "orange",
	Expired: "red",
	Replaced: "gray",
	Lost: "red",
	Returned: "blue",
	"Returned to Stock": "blue",
	"Written Off": "gray",
	Disposed: "darkgrey",
	Consumed: "gray",
};

upande_ppe.pill = (label, color) =>
	label
		? `<span class="indicator-pill ${color || "gray"} ppe-pill"><span>${frappe.utils.escape_html(
				__(label)
		  )}</span></span>`
		: "";

// Status > Hold / Close …, as on a Purchase Order: asks for a reason where one is needed
upande_ppe.status_action = (frm, method, action, ask_reason) => {
	const run = (reason) =>
		frappe.xcall(method, { name: frm.doc.name, action, reason }).then(() => {
			frappe.show_alert({ message: __("{0}: done", [__(action)]), indicator: "green" });
			frm.reload_doc();
		});
	if (!ask_reason) return frappe.confirm(__("{0} {1}?", [__(action), frm.doc.name]), () => run());
	frappe.prompt(
		{ fieldtype: "Small Text", fieldname: "reason", label: __("Reason"), reqd: 1 },
		(v) => run(v.reason),
		__("{0} {1}", [__(action), frm.doc.name]),
		__(action)
	);
};

// A list-view cell that still filters the list on click, as Frappe's own columns do
// (a listview formatter replaces Frappe's clickable cell). `filter` defaults to field = value.
upande_ppe.filterable = (html, fieldname, value, filter) =>
	html && (filter || (value !== undefined && value !== null && value !== ""))
		? `<a class="filterable ellipsis" data-filter="${frappe.utils.escape_html(
				filter || `${fieldname},=,${value}`
		  )}">${html}</a>`
		: html;

// Frappe starts a table with one empty row; drop it (and any other empty row) before filling
upande_ppe.drop_blank_rows = (frm, table, key) => {
	const keep = (frm.doc[table] || []).filter((d) => d[key]);
	if (keep.length !== (frm.doc[table] || []).length) {
		frm.doc[table] = keep;
		keep.forEach((d, i) => (d.idx = i + 1));
	}
};

// PPE items only (a sized item listed once, as its template)
upande_ppe.ppe_item_filter_query = () => ({
	query: "upande_ppe.ppe_management.utils.ppe_item_query",
	filters: { include_templates: 1 },
});

// ── picking a held item on a line, as on any form ─────────────────────────────
// The Item field lists only the PPE items the employee holds (PPE Item Groups of PPE Settings);
// picking one finds the holding it is, asking which when the employee has several.
upande_ppe.held_items = {
	// set_query for an Item field. opts: employee(doc) -> employee, statuses, table (holdings already on it)
	query(frm, opts) {
		return (doc) => ({
			query: "upande_ppe.ppe_management.utils.held_item_query",
			filters: {
				employee: opts.employee(doc) || "",
				statuses: opts.statuses,
				exclude: opts.table ? (frm.doc[opts.table] || []).map((d) => d.ppe_assignment_item).filter(Boolean) : [],
				doctype: frm.doctype,
				docname: frm.is_new() ? "" : frm.doc.name,
			},
		});
	},

	// Resolves to the holding picked (or null). opts: employee, item_code, statuses, exclude
	pick(opts) {
		return frappe
			.xcall("upande_ppe.ppe_management.utils.get_held_item_holdings", {
				employee: opts.employee,
				item_code: opts.item_code,
				statuses: opts.statuses,
				exclude: opts.exclude || [],
				doctype: opts.frm ? opts.frm.doctype : null,
				docname: opts.frm && !opts.frm.is_new() ? opts.frm.doc.name : null,
			})
			.then((rows) => {
				if (!rows.length) {
					frappe.show_alert({ message: __("{0} does not hold {1}.", [opts.employee_name || opts.employee, opts.item_code]), indicator: "orange" });
					return null;
				}
				if (rows.length === 1) return rows[0];
				return new Promise((resolve) => {
					const label = (h) =>
						[
							h.ppe_assignment,
							__("Qty {0}", [flt(h.qty)]),
							h.issue_date ? __("issued {0}", [frappe.datetime.str_to_user(h.issue_date)]) : "",
							__(h.holding_status),
						]
							.filter(Boolean)
							.join(" · ");
					const d = new frappe.ui.Dialog({
						title: __("Which {0}?", [opts.item_code]),
						fields: [
							{
								fieldtype: "Select",
								fieldname: "holding",
								label: __("Holding"),
								reqd: 1,
								options: rows.map((h) => ({ value: h.ppe_assignment_item, label: label(h) })),
								default: rows[0].ppe_assignment_item,
							},
						],
						primary_action_label: __("Use"),
						primary_action(v) {
							d.__picked = true;
							d.hide();
							resolve(rows.find((h) => h.ppe_assignment_item === v.holding));
						},
					});
					d.onhide = () => !d.__picked && resolve(null);
					d.show();
				});
			});
	},
};

upande_ppe.holding_pill = (status) => upande_ppe.pill(status, upande_ppe.HOLDING_COLORS[status]);

// Colour the Holding Status column in any grid that has one
upande_ppe.format_holding_status = (value) => (value ? upande_ppe.holding_pill(value) : "");

// ── replacement reasons (a closed list from PPE Settings) ───────────────────

upande_ppe.reason_options = () =>
	(upande_ppe.settings().replacement_reasons || []).map((r) => r.reason);

upande_ppe.get_reason = (reason) =>
	(upande_ppe.settings().replacement_reasons || []).find((r) => r.reason === reason);

upande_ppe.setup_reason_field = (frm, fieldname, table_field) => {
	const options = upande_ppe.reason_options();
	if (table_field) {
		frm.fields_dict[table_field]?.grid.update_docfield_property(fieldname, "options", options);
	} else {
		frm.set_df_property(fieldname, "options", options);
	}
};

// ── item queries ─────────────────────────────────────────────────────────────

// A sized line offers its sizes; a new line offers items, a sized item once (its size is
// picked after), and sizes too when a code is typed
upande_ppe.set_ppe_item_query = (frm, table_field, fieldname = "item_code") => {
	frm.set_query(fieldname, table_field, (doc, cdt, cdn) => {
		const row = locals[cdt][cdn];
		return {
			query: "upande_ppe.ppe_management.utils.ppe_item_query",
			filters: row.template_item ? { template: row.template_item } : { pick: 1 },
		};
	});
};

// ── item codes ───────────────────────────────────────────────────────────────

// How an item is named to people: its code, with its name when that says more
upande_ppe.item_label = (code, name) =>
	!code ? name || "" : name && name !== code ? `${code}: ${name}` : code;

// Item columns in PPE tables always show the item code (Frappe may show only the name when
// Item is set to show titles in links). Next to an Item Name column, the code alone; else code: name.
upande_ppe.show_item_codes = (frm) => {
	(frm.meta.fields || [])
		.filter((tdf) => tdf.fieldtype === "Table")
		.forEach((tdf) => {
			const fields = frappe.get_meta(tdf.options)?.fields || [];
			fields
				.filter((df) => df.fieldtype === "Link" && df.options === "Item")
				.forEach((df) => {
					const name_df = fields.find((x) => x.fetch_from === `${df.fieldname}.item_name`);
					const with_name = !(name_df && name_df.in_list_view && !name_df.hidden);
					const meta_df = frappe.meta.get_docfield(tdf.options, df.fieldname);
					if (!meta_df) return;
					meta_df.formatter = (value, field, options, doc) => {
						if (!value) return "";
						const name = with_name && name_df ? doc?.[name_df.fieldname] : null;
						const label = with_name ? upande_ppe.item_label(value, name) : value;
						return frappe.form.formatters.Link(value, field, { ...(options || {}), label }, doc);
					};
				});
		});
};
[...upande_ppe.SUBMITTABLE, "PPE Kit"].forEach((doctype) =>
	frappe.ui.form.on(doctype, { setup: (frm) => upande_ppe.show_item_codes(frm) })
);

// ── sizes ────────────────────────────────────────────────────────────────────

const SIZES_METHOD = "upande_ppe.ppe_management.sizes";

upande_ppe.sizes = {
	// A line's item was just set: a sized item takes the employee's size, or asks for it;
	// a size shows in the Size column. opts: as for choose() (employee or employee_field)
	on_item_change(frm, cdt, cdn, opts = {}) {
		if (frm._ppe_sizing) return;
		const row_ = locals[cdt][cdn];
		const employee = opts.employee || (opts.employee_field ? row_[opts.employee_field] : null);
		const row = locals[cdt][cdn];
		if (!row.item_code) return frappe.model.set_value(cdt, cdn, "size", "");
		const code = row.item_code;
		return frappe
			.xcall(`${SIZES_METHOD}.get_size_choices`, {
				item_codes: [code],
				warehouse: row.warehouse || frm.doc.issue_warehouse,
				employee: employee || null,
			})
			.then((r) => {
				const info = r[code];
				if (row.item_code !== code) return;
				if (!info) {
					frappe.model.set_value(cdt, cdn, "size", "");
					if (row.template_item && row.template_item !== code) frappe.model.set_value(cdt, cdn, "template_item", "");
					return;
				}
				if (row.template_item !== info.template) frappe.model.set_value(cdt, cdn, "template_item", info.template);
				if (code !== info.template) {
					const size = info.sizes.find((s) => s.item_code === code);
					frappe.model.set_value(cdt, cdn, "size", size ? size.size : "");
					return;
				}
				// The template itself: use the employee's size, else ask
				frappe.model.set_value(cdt, cdn, "size", "");
				if (info.suggested) {
					frappe.model.set_value(cdt, cdn, "item_code", info.suggested);
					frappe.show_alert({
						message: __("{0}: size {1}, {2}", [
							info.template_name || info.template,
							(info.sizes.find((s) => s.item_code === info.suggested) || {}).size || info.suggested,
							info.source === "profile" ? __("from the employee's sizes") : __("as last issued"),
						]),
						indicator: "green",
					});
				} else {
					upande_ppe.sizes.choose(frm, { table: row.parentfield, rows: [row.name], ...opts });
				}
			});
	},

	// Lines whose item comes in sizes: the ones still waiting first.
	sized_rows(frm, table, only_missing) {
		return (frm.doc[table] || []).filter((d) => d.item_code && (d.template_item || d.size) && (!only_missing || !d.size));
	},

	/* The size picker: each line's sizes as buttons with their stock; the employee's size
	   is preselected. opts: {table, rows?: [row names], employee?: one employee for all,
	   employee_field?: the row field holding each line's employee (Bulk)} */
	choose(frm, opts) {
		const table = opts.table || "items";
		let rows = (frm.doc[table] || []).filter((d) => d.item_code && (!opts.rows || opts.rows.includes(d.name)));
		if (!rows.length) return;
		const warehouse = frm.doc.issue_warehouse;
		frappe
			.xcall(`${SIZES_METHOD}.get_size_choices`, {
				item_codes: [...new Set(rows.map((d) => d.item_code))],
				warehouse,
				employee: opts.employee || null,
			})
			.then((info) => {
				rows = rows.filter((d) => info[d.item_code]);
				if (!rows.length) {
					frappe.msgprint(__("None of these items comes in sizes."), __("Choose Sizes"));
					return;
				}
				const missing = rows.filter((d) => d.item_code === info[d.item_code].template);
				if (!opts.rows && missing.length) rows = missing;
				const picked = {};
				rows.forEach((d) => {
					const i = info[d.item_code];
					picked[d.name] = d.item_code !== i.template ? d.item_code : opts.employee ? i.suggested || "" : "";
				});
				const d = new frappe.ui.Dialog({
					title: __("Choose Sizes"),
					size: rows.length > 6 || opts.employee_field ? "large" : "",
					fields: [{ fieldtype: "HTML", fieldname: "sizes_html" }],
					primary_action_label: __("Apply"),
					primary_action() {
						const changed = rows.filter((r) => picked[r.name] && picked[r.name] !== r.item_code);
						d.hide();
						// The sizes are known here, so the lines' own item handler need not look them up
						frm._ppe_sizing = true;
						Promise.all(
							changed.map((r) => {
								const i = info[r.item_code];
								const code = picked[r.name];
								return frappe.model.set_value(r.doctype, r.name, {
									template_item: i.template,
									item_code: code,
									size: (i.sizes.find((s) => s.item_code === code) || {}).size || "",
								});
							})
						).finally(() => {
							frm._ppe_sizing = false;
							frm.refresh_field(table);
							upande_ppe.sizes.add_button(frm, table, opts);
							if (changed.length) frappe.show_alert({ message: __("Size set on {0} lines", [changed.length]), indicator: "green" });
						});
					},
				});
				const $body = d.get_field("sizes_html").$wrapper;
				const esc = frappe.utils.escape_html;
				const groups = {};
				rows.forEach((r) => (groups[info[r.item_code].template] ||= []).push(r));
				const html = Object.entries(groups)
					.map(([template, group]) => {
						const i = info[group[0].item_code];
						const all = opts.employee_field && group.length > 1
							? `<div class="ppe-size-all text-muted small">${__("All below")}: ${i.sizes
									.map((s) => `<button type="button" class="btn btn-xs btn-default ppe-size-all-btn" data-template="${esc(template)}" data-code="${esc(s.item_code)}">${esc(s.size || s.item_code)}</button>`)
									.join(" ")}</div>`
							: "";
						const lines = group
							.map((r) => {
								const who = opts.employee_field
									? `<div class="ppe-size-who">${esc(r[`${opts.employee_field}_name`] || r[opts.employee_field] || "")}</div>`
									: `<div class="ppe-size-who">${__("Row {0}", [r.idx])}</div>`;
								const chips = i.sizes
									.map((s) => {
										const stock = warehouse ? flt(s.actual_qty) : null;
										const cls = [
											"ppe-size-chip",
											picked[r.name] === s.item_code ? "selected" : "",
											stock === 0 ? "no-stock" : "",
										].join(" ");
										return `<button type="button" class="${cls}" data-row="${esc(r.name)}" data-code="${esc(s.item_code)}" title="${esc(upande_ppe.item_label(s.item_code, s.item_name))}">
											<span class="ppe-size-value">${esc(s.size || s.item_code)}</span>
											${stock === null ? "" : `<span class="ppe-size-stock">${stock ? __("{0} in stock", [stock]) : __("none")}</span>`}
										</button>`;
									})
									.join("");
								const hint = !opts.employee_field && i.suggested && picked[r.name] === i.suggested && r.item_code === i.template
									? `<span class="text-muted small">${i.source === "profile" ? __("from the employee's sizes") : __("as last issued")}</span>`
									: "";
								return `<div class="ppe-size-line">${who}<div class="ppe-size-chips">${chips}</div>${hint}</div>`;
							})
							.join("");
						return `<div class="ppe-size-group">
							<div class="ppe-size-item">${esc(upande_ppe.item_label(template, i.template_name))}
								<span class="text-muted small">${esc(i.attributes.join(" / "))}</span></div>
							${all}${lines}</div>`;
					})
					.join("");
				$body.html(
					`<div class="ppe-sizes">${html}</div>
					<div class="text-muted small">${
						opts.employee_field
							? __("Sizes picked here are kept for each employee once the assignment is submitted.")
							: __("Sizes picked here are kept for the employee once the request is submitted, and fill in next time.")
					}${warehouse ? " " + __("Stock is in {0}.", [esc(warehouse)]) : ""}</div>`
				);
				const select = (row, code) => {
					picked[row] = code;
					$body.find(`.ppe-size-chip[data-row="${CSS.escape(row)}"]`).each(function () {
						$(this).toggleClass("selected", this.dataset.code === code);
					});
				};
				$body.on("click", ".ppe-size-chip", function () {
					select(this.dataset.row, this.dataset.code);
				});
				$body.on("click", ".ppe-size-all-btn", function () {
					(groups[this.dataset.template] || []).forEach((r) => select(r.name, this.dataset.code));
				});
				d.show();
			});
	},

	// The "Choose Sizes" button over a table, while there are sized lines to set
	add_button(frm, table, opts) {
		const grid = frm.get_field(table)?.grid;
		if (!grid) return;
		// Frappe keeps grid buttons by label, and this label carries a count
		Object.keys(grid.custom_buttons || {}).forEach((label) => {
			if (grid.custom_buttons[label].hasClass("ppe-choose-sizes")) {
				grid.custom_buttons[label].remove();
				delete grid.custom_buttons[label];
			}
		});
		if (frm.doc.docstatus !== 0 || !upande_ppe.sizes.sized_rows(frm, table).length) return;
		const missing = upande_ppe.sizes.sized_rows(frm, table, true).length;
		const btn = grid.add_custom_button(
			missing ? __("Choose Sizes ({0} missing)", [missing]) : __("Choose Sizes"),
			() => upande_ppe.sizes.choose(frm, { table, ...opts })
		);
		btn.addClass("ppe-choose-sizes").toggleClass("btn-warning", !!missing);
	},
};

// ── activity timeline (from the PPE Audit Log) ───────────────────────────────

const ACTIVITY_CATEGORIES = {
	Holding: { color: "blue", label: "PPE Movement" },
	Stock: { color: "purple", label: "Stock" },
	Approval: { color: "cyan", label: "Approval" },
	Acknowledgement: { color: "green", label: "Acknowledgement" },
	Charge: { color: "orange", label: "Cost Recovery" },
	Configuration: { color: "gray", label: "Settings" },
};

upande_ppe.render_activity = (frm, fieldname = "activity_html") => {
	const field = frm.get_field(fieldname);
	if (!field || frm.is_new()) return;
	frappe
		.xcall("upande_ppe.ppe_management.utils.get_activity", { doctype: frm.doctype, name: frm.doc.name })
		.then((rows) => upande_ppe.draw_activity(field.$wrapper, rows));
};

upande_ppe.draw_activity = ($wrapper, rows, state = { category: "", limit: 40 }) => {
	const esc = frappe.utils.escape_html;
	if (!rows.length) {
		$wrapper.html(`<div class="text-muted small ppe-empty">${__("No PPE activity recorded yet.")}</div>`);
		return;
	}
	const counts = {};
	rows.forEach((r) => (counts[r.category] = (counts[r.category] || 0) + 1));
	const shown = rows.filter((r) => !state.category || r.category === state.category);

	const chip = (key, label, n) =>
		`<button class="btn btn-xs ${state.category === key ? "btn-primary" : "btn-default"} ppe-act-chip" data-category="${key}">
			${esc(label)} <span class="ppe-act-count">${n}</span></button>`;
	const chips =
		chip("", __("All"), rows.length) +
		Object.keys(ACTIVITY_CATEGORIES)
			.filter((c) => counts[c])
			.map((c) => chip(c, __(ACTIVITY_CATEGORIES[c].label), counts[c]))
			.join("");

	const day_label = (ts) => {
		const d = frappe.datetime.str_to_obj(ts);
		const today = frappe.datetime.str_to_obj(frappe.datetime.get_today());
		const days = Math.round((today - new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 864e5);
		if (days === 0) return __("Today");
		if (days === 1) return __("Yesterday");
		return frappe.datetime.str_to_user(ts.slice(0, 10));
	};
	const qty = (r) => (flt(r.qty) ? ` × ${format_number(r.qty, null, 0).replace(/\.0+$/, "")}` : "");
	const entry = (r) => {
		const cat = ACTIVITY_CATEGORIES[r.category] || { color: "gray", label: r.category };
		const what = upande_ppe.item_label(r.item_code, r.item_name);
		const status =
			r.from_status || r.to_status
				? `<div class="ppe-act-status">${r.from_status ? upande_ppe.holding_pill(r.from_status) + ' <span class="text-muted">→</span> ' : ""}${
						r.to_status ? upande_ppe.holding_pill(r.to_status) : ""
				  }</div>`
				: "";
		const ref = r.reference_name
			? `<a href="${frappe.utils.get_form_link(r.reference_doctype, r.reference_name)}">${esc(__(r.reference_doctype))} ${esc(
					r.reference_name
			  )}</a>`
			: r.automatic
			? `<span>${__("Automatic (daily check)")}</span>`
			: "";
		const amount = flt(r.amount) ? ` · ${format_currency(r.amount)}` : "";
		return `<div class="ppe-act-entry">
			<span class="ppe-act-dot ${cat.color}" title="${esc(__(cat.label))}"></span>
			<div class="ppe-act-body">
				<div class="ppe-act-title"><b>${esc(r.event)}</b>${what ? ` <span class="text-muted">· ${esc(what)}${qty(r)}</span>` : ""}${amount}</div>
				${status}
				${r.remarks ? `<div class="ppe-act-remarks">${esc(r.remarks).replace(/\n/g, "<br>")}</div>` : ""}
				<div class="ppe-act-meta">${esc(r.automatic ? __("System") : r.user_fullname || r.user)} · ${frappe.datetime.str_to_user(
					r.timestamp
				).split(" ").slice(1).join(" ")}${ref ? " · " + ref : ""}</div>
			</div>
		</div>`;
	};

	let html = "";
	let last_day = null;
	shown.slice(0, state.limit).forEach((r) => {
		const day = day_label(r.timestamp);
		if (day !== last_day) {
			html += `<div class="ppe-act-day">${esc(day)}</div>`;
			last_day = day;
		}
		html += entry(r);
	});
	const more =
		shown.length > state.limit
			? `<button class="btn btn-xs btn-default ppe-act-more">${__("Show {0} more", [shown.length - state.limit])}</button>`
			: "";

	$wrapper.html(`
		<div class="ppe-activity">
			<div class="ppe-act-chips">${chips}</div>
			<div class="ppe-act-list">${html}</div>
			${more}
			<div class="text-muted small mt-3">${__(
				"From the PPE Audit Log. Entries cannot be edited or deleted. Open the PPE Audit Log report to filter across all documents."
			)}</div>
		</div>`);
	$wrapper.find(".ppe-act-chip").on("click", function () {
		upande_ppe.draw_activity($wrapper, rows, { category: $(this).attr("data-category"), limit: 40 });
	});
	$wrapper.find(".ppe-act-more").on("click", () =>
		upande_ppe.draw_activity($wrapper, rows, { category: state.category, limit: state.limit + 40 })
	);
};

// ── row picker dialog ────────────────────────────────────────────────────────
// opts: {title, rows, columns: [{fieldname, label, format?}], primary_label,
//        extra_fields?, checked?, action(selected_rows, dialog_values)}

upande_ppe.pick_rows = (opts) => {
	const rows = opts.rows || [];
	if (!rows.length) {
		frappe.msgprint({ message: opts.empty_message || __("Nothing to pick."), indicator: "blue" });
		return;
	}
	const d = new frappe.ui.Dialog({
		title: opts.title,
		size: "extra-large",
		fields: [
			...(opts.extra_fields || []),
			{ fieldtype: "HTML", fieldname: "rows_html" },
		],
		primary_action_label: opts.primary_label || __("Add"),
		primary_action(values) {
			const picked = [];
			d.$wrapper.find("input.ppe-pick:checked").each(function () {
				picked.push(rows[cint($(this).attr("data-idx"))]);
			});
			if (!picked.length) {
				frappe.msgprint(__("Tick at least one row."));
				return;
			}
			opts.action(picked, values);
			d.hide();
		},
	});
	const head = opts.columns.map((c) => `<th>${__(c.label)}</th>`).join("");
	const body = rows
		.map(
			(r, i) => `<tr>
			<td><input type="checkbox" class="ppe-pick" data-idx="${i}" ${opts.checked ? "checked" : ""}></td>
			${opts.columns
				.map(
					(c) =>
						`<td>${c.format ? c.format(r[c.fieldname], r) : frappe.utils.escape_html(r[c.fieldname] ?? "")}</td>`
				)
				.join("")}
		</tr>`
		)
		.join("");
	d.fields_dict.rows_html.$wrapper.html(`
		<div class="ppe-pick-table">
			<div class="mb-2"><a class="ppe-toggle-all small">${__("Select / clear all")}</a>
			<span class="text-muted small ml-2">${rows.length} ${__("rows")}</span></div>
			<div style="max-height: 55vh; overflow:auto">
			<table class="table table-sm table-bordered"><thead><tr><th style="width:30px"></th>${head}</tr></thead>
			<tbody>${body}</tbody></table></div>
		</div>`);
	d.$wrapper.find(".ppe-toggle-all").on("click", () => {
		const boxes = d.$wrapper.find("input.ppe-pick");
		boxes.prop("checked", !boxes.first().prop("checked"));
	});
	d.show();
	return d;
};

// ── outcome dialog (Receive Returned PPE, Receive for Cleaning, ...) ─────────
// opts: {title, rows, columns, outcome_label, outcomes, remark_label,
//        require_remark_for?: [outcome], primary_label, action(rows_with_outcome)}

upande_ppe.outcome_dialog = (opts) => {
	const rows = (opts.rows || []).map((r) => Object.assign({}, r));
	if (!rows.length) {
		frappe.msgprint({ message: opts.empty_message || __("Nothing to process."), indicator: "blue" });
		return;
	}
	const option_html = (selected) =>
		["", ...opts.outcomes]
			.map((o) => `<option value="${o}" ${o === selected ? "selected" : ""}>${__(o) || "—"}</option>`)
			.join("");
	const d = new frappe.ui.Dialog({
		title: opts.title,
		size: "extra-large",
		fields: [
			{
				fieldtype: "Select",
				fieldname: "set_all",
				label: __("Set all to"),
				options: ["", ...opts.outcomes],
				change() {
					const v = d.get_value("set_all");
					if (v) d.$wrapper.find("select.ppe-outcome").val(v);
				},
			},
			...(opts.extra_fields || []),
			{ fieldtype: "HTML", fieldname: "rows_html" },
		],
		primary_action_label: opts.primary_label || __("Confirm"),
		primary_action(values) {
			const out = [];
			let error = null;
			d.$wrapper.find("tr.ppe-outcome-row").each(function () {
				const r = rows[cint($(this).attr("data-idx"))];
				const outcome = $(this).find("select.ppe-outcome").val();
				const remarks = $(this).find("input.ppe-remark").val();
				if (!outcome) return;
				if ((opts.require_remark_for || []).includes(outcome) && !remarks) {
					error = __("Add a remark for {0} ({1}).", [r.item_name || r.item_code, __(outcome)]);
				}
				out.push(Object.assign({}, r, { outcome, remarks }));
			});
			if (error) return frappe.msgprint(error);
			if (!out.length) return frappe.msgprint(__("Set an outcome on at least one row. Rows left blank stay open."));
			d.hide();
			opts.action(out, values);
		},
	});
	const head = opts.columns.map((c) => `<th>${__(c.label)}</th>`).join("");
	const body = rows
		.map(
			(r, i) => `<tr class="ppe-outcome-row" data-idx="${i}">
			${opts.columns
				.map(
					(c) =>
						`<td>${c.format ? c.format(r[c.fieldname], r) : frappe.utils.escape_html(r[c.fieldname] ?? "")}</td>`
				)
				.join("")}
			<td style="min-width:170px"><select class="form-control input-xs ppe-outcome">${option_html(
				r.default_outcome
			)}</select></td>
			<td style="min-width:200px"><input type="text" class="form-control input-xs ppe-remark"
				placeholder="${__(opts.remark_label || "Remarks")}" value="${frappe.utils.escape_html(r.default_remark || "")}"></td>
		</tr>`
		)
		.join("");
	d.fields_dict.rows_html.$wrapper.html(`
		<div style="max-height: 55vh; overflow:auto">
		<table class="table table-sm table-bordered"><thead><tr>${head}
			<th>${__(opts.outcome_label || "Outcome")}</th><th>${__(opts.remark_label || "Remarks")}</th></tr></thead>
		<tbody>${body}</tbody></table></div>
		<div class="text-muted small">${__("Rows left blank stay open and can be processed later.")}</div>`);
	d.show();
	return d;
};

// ── report pop-up (View menus) ──────────────────────────────────────────────
// A quick look at a report with the form's filters, in a pop-up; Open Full Report goes to the
// report page with the same filters. Links open in Frappe's side panel preview, as in reports.
const PREVIEW_ROWS = 100;

upande_ppe.preview_report = (report_name, filters, title) => {
	const esc = frappe.utils.escape_html;
	const d = new frappe.ui.Dialog({
		title: title || __(report_name),
		size: "extra-large",
		fields: [{ fieldtype: "HTML", fieldname: "body" }],
		primary_action_label: __("Open Full Report"),
		primary_action() {
			d.hide();
			frappe.route_options = filters;
			frappe.set_route("query-report", report_name);
		},
	});
	const $body = d.get_field("body").$wrapper;
	$body.html(`<div class="text-muted">${__("Loading…")}</div>`);
	// Lets a side panel preview layer above this pop-up
	d.onhide = () => {
		document.body.classList.remove("ppe-preview-open");
		if (frappe.ui._side_panel?.is_open()) frappe.ui._side_panel.close();
	};
	document.body.classList.add("ppe-preview-open");
	d.show();

	frappe
		.xcall("frappe.desk.query_report.run", { report_name, filters, ignore_prepared_report: true })
		.then((r) => {
			const columns = (r.columns || []).filter((c) => c && typeof c === "object" && !c.hidden);
			const rows = (r.result || []).filter((row) => row && !Array.isArray(row)); // drop the total row
			const summary = (r.report_summary || [])
				.map(
					(s) => `<div class="ppe-preview-stat">
						<div class="ppe-preview-stat-value ${(s.indicator || "").toLowerCase()}">${frappe.format(s.value, {
						fieldtype: s.datatype || "Data",
					})}</div>
						<div class="ppe-preview-stat-label">${esc(s.label)}</div></div>`
				)
				.join("");
			if (!rows.length) {
				$body.html(`${summary ? `<div class="ppe-preview-stats">${summary}</div>` : ""}
					<div class="text-muted ppe-empty">${__("Nothing to show for these filters.")}</div>`);
				return;
			}
			const head = columns.map((c) => `<th>${esc(c.label)}</th>`).join("");
			const body = rows
				.slice(0, PREVIEW_ROWS)
				.map(
					(row) =>
						`<tr>${columns
							.map((c) => `<td>${row[c.fieldname] == null ? "" : frappe.format(row[c.fieldname], c, { inline: true }, row)}</td>`)
							.join("")}</tr>`
				)
				.join("");
			const more =
				rows.length > PREVIEW_ROWS
					? `<div class="text-muted small mt-2">${__("Showing {0} of {1}. Open the full report for all of them.", [
							PREVIEW_ROWS,
							rows.length,
					  ])}</div>`
					: "";
			$body.html(`
				${summary ? `<div class="ppe-preview-stats">${summary}</div>` : ""}
				<div class="ppe-preview-table"><table class="table table-sm table-hover">
					<thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>${more}`);
		});

	// Link cells preview in the side panel instead of leaving the pop-up
	$body.on("click", "a[data-doctype][data-name]", function (e) {
		if (!frappe.ui.split_view_enabled?.() || e.ctrlKey || e.metaKey || e.shiftKey) return;
		e.preventDefault();
		e.stopPropagation();
		const { doctype, name } = this.dataset;
		frappe.require("side_panel.bundle.js").then(() => frappe.ui.get_side_panel().open(doctype, name));
	});
	return d;
};

// Opens ERPNext's print view on the given format, where the letterhead, language and
// page settings can be chosen before printing or downloading a PDF.
upande_ppe.open_print = (frm, print_format, doctype, name) => {
	doctype = doctype || frm.doctype;
	name = name || frm.doc.name;
	// The print page needs the real form (toolbar, shortcuts), as Frappe's own Print button passes
	if (frm && frm.doctype === doctype && frm.doc.name === name) frappe.route_options = { frm };
	frappe.set_route("print", doctype, name);
	// Then pick our format once the page has built its sidebar (it loads asynchronously)
	let tries = 0;
	const pick = () => {
		const $input = $(frappe.container.page).find('input[data-fieldname="print_format"]');
		if (!$input.length || frappe.get_route()[0] !== "print") {
			if (++tries < 40) setTimeout(pick, 150);
			return;
		}
		if ($input.val() !== print_format) $input.val(print_format).trigger("change");
	};
	setTimeout(pick, 150);
};

// Opens ERPNext's email composer to send a PPE form to the employee as a PDF, with their
// email filled in. The email is kept on the document's timeline like any other.
upande_ppe.email_form = (frm, print_format, subject) => {
	const employee = frm.doctype === "Employee" ? frm.doc.name : frm.doc.employee;
	const open = (email) => {
		if (!email) {
			frappe.show_alert({
				message: __("No email on the Employee record; type the address in the email."),
				indicator: "orange",
			});
		}
		new frappe.views.CommunicationComposer({
			frm,
			doc: frm.doc,
			recipients: email || "",
			subject: subject || `${__(print_format)}: ${frm.doc.employee_name || ""} (${frm.doc.name})`,
			message: __("Dear {0},<br><br>Please find your {1} attached.<br><br>", [
				frappe.utils.escape_html(frm.doc.employee_name || ""),
				__(print_format),
			]),
			attach_document_print: true,
			print_format,
		});
	};
	if (!employee) return open(null);
	frappe.db
		.get_value("Employee", employee, ["prefered_email", "company_email", "personal_email", "user_id"])
		.then(({ message: e }) => open(e && (e.prefered_email || e.company_email || e.personal_email || e.user_id)));
};

// Print Format names are unique, so each charge doctype has its own pair
upande_ppe.CHARGE_PRINT_FORMATS = {
	"PPE Assignment": { show_cause: "PPE Show-Cause Letter", consent: "PPE Cost Recovery Consent Form" },
	"PPE Repair": { show_cause: "PPE Repair Show-Cause Letter", consent: "PPE Repair Cost Recovery Consent Form" },
	"PPE Exit Clearance": { show_cause: "PPE Exit Show-Cause Letter", consent: "PPE Exit Cost Recovery Consent Form" },
};

// ── cost recovery (PPE Assignment, PPE Repair, PPE Exit Clearance) ───────────

upande_ppe.charges = {
	call(frm, action, args) {
		return frappe
			.xcall("upande_ppe.ppe_management.charges.charge_action", {
				doctype: frm.doctype,
				name: frm.doc.name,
				action,
				args: args || {},
			})
			.then((r) => {
				frm.reload_doc();
				return r;
			});
	},

	refresh(frm) {
		const s = upande_ppe.settings();
		const doc = frm.doc;
		const show = s.enable_ppe_charges && doc.has_chargeable_lines;
		frm.toggle_display("charge_tab", !!show);
		if (!show || doc.docstatus !== 1) return;

		const group = __("Actions");
		const status = doc.charge_status;
		const can_write = frm.perm[0] && frm.perm[0].write;
		const approver = s.is_charge_approver;
		const fmt = (v) => format_currency(v, doc.currency || frappe.defaults.get_default("currency"));

		const colors = {
			"Pending Show-Cause": "orange",
			"Show-Cause Issued": "orange",
			"Response Received": "blue",
			Approved: "blue",
			Waived: "gray",
			"Partly Recovered": "yellow",
			Recovered: "green",
			"Written Off": "gray",
		};
		if (status) {
			frm.dashboard.add_indicator(
				__("Charge: {0} ({1})", [__(status), fmt(doc.approved_amount || doc.computed_amount)]),
				colors[status] || "gray"
			);
		}

		if (!can_write) return;
		const me = this;
		// One guided entry instead of a button per step
		if (status) frm.add_custom_button(__("Cost Recovery"), () => me.open(frm), group);

		// Documents created by the recovery stay under Create
		if (status === "Approved" && doc.signed_consent_form) {
			if (doc.recovery_method === "Payroll Deduction" && !doc.additional_salary) {
				frm.add_custom_button(__("Additional Salary"), () => me.call(frm, "create_additional_salary"), __("Create"));
			}
			if (doc.recovery_method === "Final Dues" && !doc.full_and_final_statement) {
				frm.add_custom_button(__("Add to Full and Final"), () => me.call(frm, "add_to_final_dues"), __("Create"));
			}
		}
		if (["Approved", "Partly Recovered"].includes(status) && doc.recovery_method === "Direct Payment") {
			frm.add_custom_button(__("Payment Entry"), () => me.payment_entry(frm), __("Create"));
		}
	},

	payment_entry(frm) {
		this.call(frm, "make_payment_entry").then((pe) => {
			const d = frappe.model.sync(pe)[0];
			frappe.set_route("Form", d.doctype, d.name);
		});
	},

	// The guided panel: where the charge is, what that means, and only the actions that fit now
	open(frm) {
		const me = this;
		const doc = frm.doc;
		const s = upande_ppe.settings();
		const approver = s.is_charge_approver;
		const status = doc.charge_status;
		const pf = upande_ppe.CHARGE_PRINT_FORMATS[frm.doctype];
		const fmt = (v) => format_currency(v, doc.currency || frappe.defaults.get_default("currency"));
		const steps = ["Show-cause letter", "Employee's response", "Decision", "Consent / payment", "Recovered"];
		const at = {
			"Pending Show-Cause": 0,
			"Show-Cause Issued": 1,
			"Response Received": 2,
			Approved: 3,
			"Partly Recovered": 4,
			Recovered: 5,
		}[status];

		const actions = [];
		const add = (label, fn, primary) => actions.push({ label, fn, primary });
		const send_letter = (how) => (how === "Email" ? upande_ppe.email_form(frm, pf.show_cause) : upande_ppe.open_print(frm, pf.show_cause));
		let explain = "";

		if (status === "Pending Show-Cause") {
			explain = __("Before any charge, the employee gets a show-cause letter explaining what it is for and asking for their response.");
			add(__("Issue Letter and Print"), () => me.call(frm, "issue_show_cause", {}).then(() => send_letter("Print")), true);
			add(__("Issue Letter and Email"), () => me.call(frm, "issue_show_cause", {}).then(() => send_letter("Email")));
		} else if (status === "Show-Cause Issued") {
			explain = __("Waiting for the employee's response to the letter dated {0}. Record what they said and attach their signed response.", [
				frappe.datetime.str_to_user(doc.show_cause_date),
			]);
			add(__("Record Employee's Response"), () => me.response_dialog(frm), true);
			add(__("Print Letter Again"), () => send_letter("Print"));
			add(__("Email Letter Again"), () => send_letter("Email"));
		} else if (status === "Response Received") {
			explain = __("The employee {0} on {1}. {2}", [
				__(doc.employee_response || "").toLowerCase(),
				frappe.datetime.str_to_user(doc.response_date),
				approver ? __("As charge approver, decide: approve a recovery or waive it.") : __("Waiting for the charge approver ({0}) to decide.", [s.charge_approver_role]),
			]);
			if (approver) add(__("Approve Charge"), () => me.approve_dialog(frm), true);
			add(__("Change Response"), () => me.response_dialog(frm));
		} else if (status === "Approved" && ["Payroll Deduction", "Final Dues"].includes(doc.recovery_method)) {
			explain = doc.signed_consent_form
				? __("Consent is signed. Create the {0} from the Create menu to recover {1}.", [
						doc.recovery_method === "Payroll Deduction" ? __("Additional Salary") : __("Full and Final line"),
						fmt(doc.approved_amount),
				  ])
				: __("{0} approved for recovery through {1}. The employee must sign a consent form before anything is deducted: print or email it, then attach the signed copy.", [
						fmt(doc.approved_amount),
						__(doc.recovery_method).toLowerCase(),
				  ]);
			if (!doc.signed_consent_form) {
				add(__("Print Consent Form"), () => me.call(frm, "stamp_consent").then(() => upande_ppe.open_print(frm, pf.consent)), !doc.consent_form_generated_on);
				add(__("Email Consent Form"), () => me.call(frm, "stamp_consent").then(() => upande_ppe.email_form(frm, pf.consent)));
				if (doc.consent_form_generated_on) add(__("Attach Signed Consent"), () => me.consent_dialog(frm), true);
			}
		} else if (["Approved", "Partly Recovered"].includes(status) && doc.recovery_method === "Direct Payment") {
			explain = __("{0} to be paid directly by the employee; {1} outstanding. Record each payment as a Payment Entry.", [
				fmt(doc.approved_amount),
				fmt(doc.outstanding_amount),
			]);
			add(__("Record a Payment"), () => me.payment_entry(frm), true);
		} else {
			explain = {
				Recovered: __("Fully recovered."),
				Waived: __("Waived: nothing is recovered. {0}", [frappe.utils.escape_html(doc.decision_remarks || "")]),
				"Written Off": __("Written off."),
				"Partly Recovered": __("Being recovered; {0} outstanding.", [fmt(doc.outstanding_amount)]),
			}[status] || "";
		}
		if (approver && ["Pending Show-Cause", "Show-Cause Issued", "Response Received"].includes(status)) {
			add(__("Waive Charge"), () =>
				frappe.prompt(
					{ fieldtype: "Small Text", fieldname: "decision_remarks", label: __("Why is it waived?"), reqd: 1 },
					(v) => me.call(frm, "waive", v),
					__("Waive Charge"),
					__("Waive")
				)
			);
		}

		const track =
			at === undefined
				? ""
				: `<div class="ppe-journey"><div class="ppe-track">${steps
						.map(
							(label, i) => `<div class="ppe-step ${i < at ? "done" : i === at ? "current" : "pending"}">
								<div class="ppe-step-dot">${i < at ? "✓" : i === at ? "•" : ""}</div>
								<div class="ppe-step-label">${__(label)}</div></div>`
						)
						.join("")}</div></div>`;
		const d = new frappe.ui.Dialog({
			title: __("Cost Recovery · {0}", [fmt(doc.approved_amount || doc.computed_amount)]),
			size: "large",
			fields: [{ fieldtype: "HTML", fieldname: "body" }],
		});
		d.get_field("body").$wrapper.html(`
			${track}
			<p class="mt-3">${explain}</p>
			<div class="ppe-guided-actions">${actions
				.map((a, i) => `<button class="btn btn-sm ${a.primary ? "btn-primary" : "btn-default"}" data-i="${i}">${a.label}</button>`)
				.join("")}</div>`);
		d.$wrapper.find(".ppe-guided-actions button").on("click", function () {
			d.hide();
			actions[cint($(this).attr("data-i"))].fn();
		});
		d.show();
	},

	response_dialog(frm) {
		const doc = frm.doc;
		const d = new frappe.ui.Dialog({
			title: __("Employee's Response"),
			fields: [
				{
					fieldtype: "Select",
					fieldname: "employee_response",
					label: __("Response"),
					options: ["", "Accepts the Charge", "Disputes the Charge", "No Response"],
					default: doc.employee_response,
					reqd: 1,
				},
				{
					fieldtype: "Attach",
					fieldname: "response_evidence",
					label: __("Signed Response"),
					description: __("The employee's signed reply: proof of what they agreed to or disputed."),
					depends_on: "eval:doc.employee_response && doc.employee_response != 'No Response'",
					mandatory_depends_on: "eval:doc.employee_response && doc.employee_response != 'No Response'",
				},
				{ fieldtype: "Date", fieldname: "response_date", label: __("Response Date"), default: doc.response_date || "Today", reqd: 1 },
				{ fieldtype: "Small Text", fieldname: "response_remarks", label: __("Remarks"), default: doc.response_remarks },
			],
			primary_action_label: __("Save Response"),
			primary_action: (v) => {
				d.hide();
				this.call(frm, "record_response", v);
			},
		});
		d.show();
	},

	consent_dialog(frm) {
		frappe.prompt(
			{ fieldtype: "Attach", fieldname: "signed_consent_form", label: __("Signed Consent Form"), reqd: 1 },
			(v) => this.call(frm, "attach_signed_consent", v),
			__("Signed Consent Form"),
			__("Attach")
		);
	},

	approve_dialog(frm) {
		const s = upande_ppe.settings();
		const methods = frm.fields_dict.recovery_method.df.options.split("\n").filter(Boolean);
		const d = new frappe.ui.Dialog({
			title: __("Approve Charge"),
			fields: [
				{
					fieldtype: "HTML",
					options: `<div class="alert alert-info small">${__(
						"Computed amount: {0}. You may reduce it. Charges apply only to loss or damage through the employee's own fault (Employment Act s.19).",
						[format_currency(frm.doc.computed_amount, frm.doc.currency)]
					)}</div>`,
				},
				{ fieldtype: "Currency", fieldname: "approved_amount", label: __("Approved Amount"), reqd: 1, default: frm.doc.computed_amount },
				{ fieldtype: "Select", fieldname: "recovery_method", label: __("Recovery Method"), options: methods, reqd: 1 },
				{
					fieldtype: "Int",
					fieldname: "installments",
					label: __("Installments (max {0})", [s.max_deduction_installments]),
					default: 1,
					depends_on: "eval:doc.recovery_method=='Payroll Deduction'",
					mandatory_depends_on: "eval:doc.recovery_method=='Payroll Deduction'",
				},
				{
					fieldtype: "Date",
					fieldname: "first_payroll_date",
					label: __("First Payroll Date"),
					depends_on: "eval:doc.recovery_method=='Payroll Deduction'",
					mandatory_depends_on: "eval:doc.recovery_method=='Payroll Deduction'",
				},
				{ fieldtype: "Small Text", fieldname: "decision_remarks", label: __("Remarks") },
			],
			primary_action_label: __("Approve"),
			primary_action: (v) => {
				d.hide();
				upande_ppe.charges.call(frm, "approve", v);
			},
		});
		d.show();
	},
};

// ── standard list indicators ────────────────────────────────────────────────

upande_ppe.status_indicator = (colors) => (doc) => {
	const s = doc.status;
	return s ? [__(s), colors[s] || "gray", `status,=,${s}`] : null;
};


// ERPNext labels every Employee link on a form with the form's employee_name, so a second Employee
// field (Inspector, Repairer, Received By) showed the wrong person. Other Employee fields use their
// own name field (inspector -> inspector_name) or just the ID; the employee field is unchanged.
$(document).on("app_ready", () => {
	const erpnext_formatter = frappe.form.link_formatters["Employee"];
	frappe.form.link_formatters["Employee"] = (value, doc, df) => {
		if (!value || !doc || !df || df.fieldname === "employee") {
			return erpnext_formatter ? erpnext_formatter(value, doc, df) : value;
		}
		const own_name = doc[`${df.fieldname}_name`];
		return own_name && own_name !== value ? `${value}: ${own_name}` : value;
	};
});
