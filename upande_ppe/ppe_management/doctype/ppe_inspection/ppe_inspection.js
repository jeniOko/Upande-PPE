// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

const INSPECTION_METHOD = "upande_ppe.ppe_management.doctype.ppe_inspection.ppe_inspection";
const UNFIT = "Unfit – Replace";
const CRITICAL_DEFECTS = ["Damaged"];
const OUTCOME_COLORS = { Draft: "red", "Fit for Use": "green", "Fit – Monitor": "orange", "Unfit – Replace": "red", Cancelled: "gray" };
const CONDITION_COLORS = { Good: "green", "Worn Out": "orange", Damaged: "red", "Not Applicable": "gray", "Not Presented": "red" };
const STANDARD = "Standard Check";
// Holdings an inspection can be done on
const INSPECTABLE = ["In Use", "Due for Replacement", "Expired"];

// Standard Check: what the inspector would usually do for each condition (they can change it)
const SUGGESTED_ACTION = { Good: "None", "Worn Out": "None", Damaged: "Replace", "Not Presented": "Replace" };

function suggest_standard_outcome(rows) {
	if (rows.some((d) => d.action === "Replace")) return UNFIT;
	if (
		rows.some(
			(d) =>
				["Clean", "Repair"].includes(d.action) ||
				["Worn Out", "Not Presented", ...CRITICAL_DEFECTS].includes(d.condition)
		)
	)
		return "Fit – Monitor";
	return "Fit for Use";
}

function suggest_outcome(rows) {
	if (rows.some((d) => d.action === "Replace" || (d.critical && CRITICAL_DEFECTS.includes(d.condition)))) return UNFIT;
	if (rows.some((d) => ["Worn Out", ...CRITICAL_DEFECTS].includes(d.condition) || ["Clean", "Repair"].includes(d.action)))
		return "Fit – Monitor";
	return "Fit for Use";
}

// "Safety Boots" / "Safety Boots and Vest" / "Safety Boots, Vest and 2 more"
function names(rows, key) {
	const list = rows.map((d) => d[key]).filter(Boolean);
	if (list.length <= 2) return list.join(__(" and "));
	return __("{0}, {1} and {2} more", [list[0], list[1], list.length - 2]);
}

function explain_outcome(doc) {
	const outcome = doc.outcome;
	if (!outcome || outcome === "Draft") return "";
	if (doc.inspection_type === STANDARD) {
		const rows = (doc.holdings || []).filter((d) => d.condition || d.action !== "None");
		if (!rows.length) return "";
		const replace = rows.filter((d) => d.action === "Replace");
		const fix = rows.filter((d) => ["Repair", "Clean"].includes(d.action));
		const watch = rows.filter((d) => d.action === "None" && ["Worn Out", "Damaged"].includes(d.condition));
		if (replace.length) return __("Unfit because {0} is marked Replace.", [names(replace, "item_name")]);
		if (fix.length) return __("Monitor because {0} needs repair or cleaning.", [names(fix, "item_name")]);
		if (watch.length) return __("Monitor because {0} is worn out or damaged.", [names(watch, "item_name")]);
		return __("Every item is in good condition.");
	}
	// Scheduled Check: the inspector may decide differently from the checklist
	const suggested = doc.suggested_outcome;
	if (suggested && outcome !== suggested) {
		return __("You changed this. The checklist alone gives {0}.", [__(suggested)]);
	}
	const points = (doc.checkpoints || []).filter((d) => d.condition);
	if (!points.length) return "";
	const unsafe = points.filter((d) => d.action === "Replace" || (d.critical && d.condition === "Damaged"));
	const fix = points.filter((d) => ["Repair", "Clean"].includes(d.action));
	const watch = points.filter((d) => ["Worn Out", "Damaged"].includes(d.condition));
	if (unsafe.length) return __("Unfit because {0} failed.", [names(unsafe, "checkpoint")]);
	if (fix.length) return __("Monitor because {0} needs repair or cleaning.", [names(fix, "checkpoint")]);
	if (watch.length) return __("Monitor because {0} is worn out or damaged.", [names(watch, "checkpoint")]);
	return __("Every checkpoint is in good condition.");
}

frappe.ui.form.on("PPE Inspection", {
	setup(frm) {
		frm.set_query("employee", () => ({ filters: { status: "Active" } }));
		frm.set_query("inspector", () => ({ filters: { status: "Active" } }));
		frm.set_query("ppe_assignment", () => ({ filters: { employee: frm.doc.employee, docstatus: 1 } }));
		frm.set_query("inspection_template", () => ({ filters: { disabled: 0 } }));
		frm.get_field("checkpoints").grid.cannot_add_rows = true;
		// Items are picked as on any form: only the PPE the employee holds is offered
		const held = (table) =>
			upande_ppe.held_items.query(frm, { employee: () => frm.doc.employee, statuses: INSPECTABLE, table });
		frm.set_query("item_code", held());
		frm.set_query("item_code", "holdings", held("holdings"));
	},

	onload(frm) {
		upande_ppe.setup_reason_field(frm, "replacement_reason");
		if (frm.is_new() && !frm.doc.inspector) {
			frappe.db
				.get_value("Employee", { user_id: frappe.session.user, status: "Active" }, "name")
				.then((r) => r.message?.name && frm.set_value("inspector", r.message.name));
		}
	},

	refresh(frm) {
		upande_ppe.setup_reason_field(frm, "replacement_reason");
		upande_ppe.setup_reason_field(frm, "replacement_reason", "holdings");
		// Coloured pills in the tables (Frappe reads a formatter from the field definition)
		const pill = (colors) => (v) => (v ? upande_ppe.pill(v, colors[v]) : "");
		frappe.meta.get_docfield("PPE Inspection Holding", "condition").formatter = pill(CONDITION_COLORS);
		frappe.meta.get_docfield("PPE Inspection Item", "condition").formatter = pill(CONDITION_COLORS);
		const checkpoints = frm.fields_dict.checkpoints.grid;
		checkpoints.refresh();
		// One click for a clean item: every point not yet checked becomes Good
		checkpoints
			.add_custom_button(__("Mark Unchecked as Good"), () => {
				(frm.doc.checkpoints || []).filter((d) => !d.condition).forEach((d) => frappe.model.set_value(d.doctype, d.name, "condition", "Good"));
			})
			.toggleClass("hidden", frm.doc.docstatus !== 0 || frm.doc.inspection_type === STANDARD || !!frm.__not_due);
		const doc = frm.doc;
		const standard = doc.inspection_type === STANDARD;
		frm.events.lock_until_due(frm);
		if (doc.docstatus === 0 && doc.scheduled_date && !frm.__not_due) {
			const overdue = doc.scheduled_date < frappe.datetime.get_today();
			frm.set_intro(
				__("{0} check, due {1}.", [
					doc.is_planned ? __("Planned") : __("Scheduled"),
					frappe.datetime.str_to_user(doc.scheduled_date),
				]) + (overdue ? " " + __("It is overdue.") : ""),
				overdue ? "red" : "blue"
			);
			if (!doc.inspection_date) frm.set_value("inspection_date", frappe.datetime.get_today());
		}
		// A Standard Check's outcome follows its items; a Scheduled Check's can be overridden
		frm.set_df_property("outcome", "read_only", standard ? 1 : 0);
		if (standard && doc.docstatus === 0) {
			frm.set_intro(
				__("Check every item the employee holds. Items marked Replace go into one draft Replacement assignment when you submit."),
				"blue"
			);
		}
		if (doc.outcome && doc.outcome !== "Draft") {
			frm.dashboard.add_indicator(__(doc.outcome), OUTCOME_COLORS[doc.outcome]);
		}
		frm.events.show_suggestion(frm);
		// Picking the item is part of scheduling, so it is there before the first save and before the due date
		if (!standard && doc.docstatus === 0) {
			frm.add_custom_button(__("PPE Assignment"), () => frm.events.get_items(frm), __("Get Items From"));
		}
		if (!standard && doc.docstatus === 0 && doc.employee && !doc.ppe_assignment_item) {
			frm.set_intro(__("Pick the Item to inspect (Get Items From > PPE Assignment schedules several at once)."), "blue");
		}
		if (doc.docstatus !== 1) return;

		if (doc.replacement_assignment) {
			frm.add_custom_button(__("Replacement"), () =>
				frappe.set_route("Form", "PPE Assignment", doc.replacement_assignment), __("View"));
		}
		if (doc.ppe_repair) {
			frm.add_custom_button(__("Repair"), () => frappe.set_route("Form", "PPE Repair", doc.ppe_repair), __("View"));
		}
		const wants_repair = (standard ? doc.holdings : doc.checkpoints || []).some((d) => d.action === "Repair");
		if (upande_ppe.settings().enable_ppe_repair && wants_repair && !doc.ppe_repair) {
			frm.add_custom_button(__("Send for Repair"), () =>
				frappe.xcall(`${INSPECTION_METHOD}.send_for_repair`, { name: doc.name }).then((name) => {
					frappe.show_alert({ message: __("Repair {0} drafted", [name]), indicator: "green" });
					frappe.set_route("Form", "PPE Repair", name);
				})
			).addClass("btn-primary");
		}
	},

	// A scheduled check cannot be done before its Due Date (or PPE Settings > Early Inspection
	// Window); until then only the schedule can change.
	lock_until_due(frm) {
		const doc = frm.doc;
		const opens =
			doc.docstatus === 0 && doc.scheduled_date && doc.inspection_type !== STANDARD
				? frappe.datetime.add_days(doc.scheduled_date, -cint(upande_ppe.settings().early_inspection_days))
				: null;
		frm.__not_due = !!opens && frappe.datetime.get_today() < opens;
		frm.__can_submit = frm.__can_submit || frm.toolbar.can_submit;
		frm.toolbar.can_submit = frm.__not_due ? () => false : frm.__can_submit;
		const reschedule = ["scheduled_date", "recurrence", "inspection_template"];
		for (const df of frm.meta.fields) {
			if (["Section Break", "Column Break", "Tab Break", "HTML", "Button"].includes(df.fieldtype)) continue;
			if (reschedule.includes(df.fieldname)) continue;
			frm.set_df_property(df.fieldname, "read_only", frm.__not_due ? 1 : df.read_only);
		}
		if (!frm.__not_due) return;
		frm.set_intro(
			__("Due {0}. It can be done from {1}; until then you can only reschedule it (Due Date, Repeat, Template).", [
				frappe.datetime.str_to_user(doc.scheduled_date),
				frappe.datetime.str_to_user(opens),
			]),
			"blue"
		);
	},

	// No inspector on submit: ask whether it is the person submitting, or for the inspector's
	// payroll number when their login is not linked to an employee.
	before_submit(frm) {
		frm.events.require_findings(frm);
		if (frm.doc.inspector) return;
		return new Promise((resolve, reject) => {
			const done = (employee) => {
				frm.doc.inspector = employee; // set directly: the submit is already under way
				frm.refresh_field("inspector");
				resolve();
			};
			const cancel = () => {
				frappe.show_alert({ message: __("Submit cancelled: the inspection needs an inspector."), indicator: "orange" });
				reject();
			};
			frappe.xcall("upande_ppe.ppe_management.doctype.ppe_inspection.ppe_inspection.find_inspector").then((me) => {
				if (me?.name) {
					const d = new frappe.ui.Dialog({
						title: __("Who did this inspection?"),
						fields: [
							{
								fieldtype: "HTML",
								options: `<p>${__("Are you the inspector, {0} ({1})?", [frappe.utils.escape_html(me.employee_name), me.name])}</p>`,
							},
						],
						primary_action_label: __("Yes, it was me"),
						primary_action() {
							d.__answered = true;
							d.hide();
							done(me.name);
						},
						secondary_action_label: __("Someone else"),
						secondary_action() {
							d.__answered = true;
							d.hide();
							frm.events.ask_inspector_number(frm, done, cancel);
						},
					});
					d.onhide = () => !d.__answered && cancel();
					d.show();
				} else {
					frm.events.ask_inspector_number(frm, done, cancel);
				}
			});
		});
	},

	// What a finished inspection needs is required only when submitting (a planned check is saved
	// and rescheduled without it), so Frappe's own check scrolls to and highlights what is missing.
	require_findings(frm) {
		frm.toggle_reqd(["inspection_date", "inspector", "wearing_ppe_at_inspection"], true);
		// Only checkpoints marked Mandatory need a Condition; Frappe then points at the first one
		// missing it. Other checkpoints and a Standard Check's items stay optional.
		if (frm.doc.inspection_type === "Standard Check") return;
		const child = frm.fields_dict.checkpoints.grid.doctype;
		(frm.doc.checkpoints || []).forEach((row) => {
			const df = frappe.meta.get_docfield(child, "condition", row.name);
			if (df) df.reqd = cint(row.critical) ? 1 : 0;
		});
	},

	ask_inspector_number(frm, done, cancel) {
		let found = null;
		const d = new frappe.ui.Dialog({
			title: __("Who did this inspection?"),
			fields: [
				{
					fieldtype: "Data",
					fieldname: "payroll_id",
					label: __("Inspector's Payroll / Employee Number"),
					reqd: 1,
					description: __("Your login is not linked to an employee record, so enter the inspector's number."),
					change() {
						const value = (d.get_value("payroll_id") || "").trim();
						found = null;
						d.get_field("match").$wrapper.html("");
						if (!value) return;
						frappe
							.xcall("upande_ppe.ppe_management.doctype.ppe_inspection.ppe_inspection.find_inspector", { number: value })
							.then((emp) => {
								found = emp;
								d.get_field("match").$wrapper.html(
									emp
										? `<div class="alert alert-success small">${frappe.utils.escape_html(emp.employee_name)} · ${emp.name}${
												emp.designation ? " · " + frappe.utils.escape_html(emp.designation) : ""
										  }</div>`
										: `<div class="alert alert-warning small">${__("No active employee has that number.")}</div>`
								);
							});
					},
				},
				{ fieldtype: "HTML", fieldname: "match" },
			],
			primary_action_label: __("Use and Submit"),
			primary_action() {
				if (!found) return frappe.msgprint(__("Enter a number that matches an active employee."));
				d.__answered = true;
				d.hide();
				done(found.name);
			},
		});
		d.onhide = () => !d.__answered && cancel();
		d.show();
	},

	employee(frm) {
		frm.set_value({ ppe_assignment: "", ppe_assignment_item: "", item_code: "" });
		if (frm.doc.inspection_type === STANDARD) frm.events.load_employee_ppe(frm, true);
	},

	inspection_type(frm) {
		frm.clear_table("holdings");
		frm.clear_table("checkpoints");
		frm.refresh();  // redraws the toolbar too: Get Items From belongs to a Scheduled Check
		if (frm.doc.employee && frm.doc.inspection_type === STANDARD) frm.events.load_employee_ppe(frm, true);
	},

	get_holdings(frm) {
		frm.events.load_employee_ppe(frm);
	},

	// Everything the employee holds, added to what is listed (rows already checked are kept)
	load_employee_ppe(frm, replace) {
		if (!frm.doc.employee) return frappe.msgprint(__("Select the employee first."));
		frappe.xcall(`${INSPECTION_METHOD}.get_employee_ppe`, { employee: frm.doc.employee }).then((rows) => {
			if (replace) frm.clear_table("holdings");
			upande_ppe.drop_blank_rows(frm, "holdings", "item_code");
			const listed = new Set((frm.doc.holdings || []).map((d) => d.ppe_assignment_item));
			const added = rows.filter((r) => !listed.has(r.ppe_assignment_item));
			added.forEach((r) => frm.add_child("holdings", r));
			frm.refresh_field("holdings");
			frm.events.update_standard_outcome(frm);
			if (!rows.length) {
				frappe.msgprint({ message: __("{0} holds no PPE at the moment.", [frm.doc.employee_name || frm.doc.employee]), indicator: "orange" });
			} else if (!replace) {
				frappe.show_alert({
					message: added.length ? __("{0} items added", [added.length]) : __("Every item the employee holds is already listed"),
					indicator: added.length ? "green" : "blue",
				});
			}
		});
	},

	// Scheduled Check: the item picked in the Item field
	item_code(frm) {
		if (frm.__setting_holding || frm.doc.docstatus !== 0) return;
		if (!frm.doc.item_code) {
			frm.doc.ppe_assignment = frm.doc.ppe_assignment_item = frm.doc.item_name = "";
			frm.refresh_fields(["ppe_assignment", "item_name"]);
			frm.clear_table("checkpoints");
			frm.refresh_field("checkpoints");
			return;
		}
		upande_ppe.held_items
			.pick({ employee: frm.doc.employee, employee_name: frm.doc.employee_name, item_code: frm.doc.item_code, statuses: INSPECTABLE })
			.then((h) => (h ? frm.events.set_holding(frm, h) : frm.set_value("item_code", "")));
	},

	update_standard_outcome(frm) {
		if (frm.doc.inspection_type !== STANDARD) return;
		const outcome = suggest_standard_outcome(frm.doc.holdings || []);
		// Both at once, then explain, so the note never compares a half-updated pair
		frm.doc.suggested_outcome = outcome;
		frm.set_value("outcome", outcome).then(() => frm.events.show_suggestion(frm));
	},

	// Get Items From > PPE Assignment: what the employee holds now, across their assignments
	get_items(frm) {
		if (!frm.doc.employee) return frappe.msgprint(__("Choose the employee first."));
		frappe
			.xcall("upande_ppe.ppe_management.utils.get_current_holdings", { employee: frm.doc.employee })
			.then((rows) => {
				upande_ppe.pick_rows({
					title: __("Get Items From PPE Assignment"),
					rows,
					empty_message: __("{0} holds no issued PPE.", [frm.doc.employee_name || frm.doc.employee]),
					columns: [
						{ fieldname: "item_name", label: "Item" },
						{
							fieldname: "ppe_assignment",
							label: "PPE Assignment",
							format: (v) => `<a href="${frappe.utils.get_form_link("PPE Assignment", v)}" target="_blank">${v}</a>`,
						},
						{ fieldname: "holding_status", label: "Status", format: (v) => upande_ppe.holding_pill(v) },
						{ fieldname: "issue_date", label: "Issued", format: (v) => (v ? frappe.datetime.str_to_user(v) : "") },
						{ fieldname: "expiry_date", label: "Expires", format: (v) => (v ? frappe.datetime.str_to_user(v) : "—") },
					],
					extra_fields: [
						{
							fieldtype: "HTML",
							options: `<div class="text-muted small">${__(
								"A Scheduled Check is for one item. Tick more and each of the others gets its own Scheduled Check with the same due date."
							)}</div>`,
						},
					],
					primary_label: __("Get Items"),
					action: (picked) => {
						frm.events.set_holding(frm, picked[0]);
						const rest = picked.slice(1).map((r) => r.ppe_assignment_item);
						if (!rest.length) return;
						const make = () =>
							frappe
								.xcall("upande_ppe.ppe_management.doctype.ppe_inspection.ppe_inspection.make_scheduled_checks", {
									name: frm.doc.name,
									rows: rest,
								})
								.then((names) =>
									frappe.msgprint({
										title: __("Scheduled Checks Created"),
										indicator: "green",
										message:
											__("One for each of the other items:") +
											"<br>" +
											names.map((n) => frappe.utils.get_form_link("PPE Inspection", n, true)).join("<br>"),
									})
								);
						// The others copy this check's due date and repeat, so save it first
						frm.save().then(make);
					},
				});
			});
	},

	set_holding(frm, h) {
		// Straight from the employee's own holdings, so no link lookups (which also need Item read rights)
		Object.assign(frm.doc, {
			ppe_assignment: h.ppe_assignment,
			ppe_assignment_item: h.ppe_assignment_item,
			item_code: h.item_code,
			item_name: h.item_name,
			inspection_template: "",
		});
		frm.__setting_holding = true;
		setTimeout(() => (frm.__setting_holding = false), 500);
		frm.refresh_fields(["ppe_assignment", "ppe_assignment_item", "item_code", "item_name", "inspection_template"]);
		frm.dirty();
		frm.clear_table("checkpoints");
		frm.refresh_field("checkpoints");
		frm.events.load_checkpoints(frm);
	},

	inspection_template(frm) {
		if (frm.doc.docstatus !== 0 || !frm.doc.ppe_assignment_item) return;
		frm.clear_table("checkpoints");
		frm.refresh_field("checkpoints");
		frm.events.load_checkpoints(frm);
	},

	load_checkpoints(frm) {
		const fill = (template) =>
			frappe.db.get_doc("PPE Inspection Template", template).then((t) => {
				frm.set_value("inspection_template", template);
				frm.clear_table("checkpoints");
				t.checkpoints.forEach((c) =>
					frm.add_child("checkpoints", {
						checkpoint: c.checkpoint,
						critical: c.critical,
						guidance: c.guidance,
						action: "None",
					})
				);
				frm.refresh_field("checkpoints");
			});
		if (frm.doc.inspection_template) return fill(frm.doc.inspection_template);
		if (!frm.doc.item_code) return;
		// The default checklist for the item's group (or its nearest parent), worked out on the server
		frappe
			.xcall("upande_ppe.ppe_management.doctype.ppe_inspection.ppe_inspection.get_template_for_item", {
				item_code: frm.doc.item_code,
			})
			.then((template) => {
				if (template) fill(template);
				else frappe.show_alert({ message: __("No inspection checklist is set up for this item's group."), indicator: "orange" });
			});
	},

	outcome(frm) {
		if (frm.doc.outcome === UNFIT && !frm.doc.mark_for_disposal) frm.set_value("mark_for_disposal", 1);
		frm.events.show_suggestion(frm);
	},

	// The checklist's suggestion shows only when the inspector's outcome differs from it
	// A plain sentence under Outcome saying why it is what it is
	show_suggestion(frm) {
		frm.set_df_property("outcome", "description", explain_outcome(frm.doc));
	},

	update_suggestion(frm) {
		const suggested = suggest_outcome(frm.doc.checkpoints || []);
		const auto = !frm.doc.outcome || frm.doc.outcome === "Draft" || frm.doc.outcome === frm.doc.suggested_outcome;
		frm.set_value("suggested_outcome", suggested);
		if (auto) frm.set_value("outcome", suggested);
		frm.events.show_suggestion(frm);
	},
});

frappe.ui.form.on("PPE Inspection Item", {
	condition(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		// A damaged Mandatory point makes the item unsafe; a damaged ordinary one usually needs repair
		if (row.condition === "Damaged" && row.action === "None") {
			frappe.model.set_value(cdt, cdn, "action", row.critical ? "Replace" : "Repair");
		}
		frm.events.update_suggestion(frm);
	},
	action(frm) {
		frm.events.update_suggestion(frm);
	},
	checkpoints_add(frm) {
		frm.events.update_suggestion(frm);
	},
});

frappe.ui.form.on("PPE Inspection Holding", {
	holdings_add(frm, cdt, cdn) {
		frappe.model.set_value(cdt, cdn, "action", "None");
		if (!frm.doc.employee) frappe.show_alert({ message: __("Select the employee first."), indicator: "orange" });
	},

	// An item picked on the line: which of the employee's holdings it is, and what it shows
	item_code(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		const clear = { ppe_assignment: "", ppe_assignment_item: "", qty: 0, issue_date: "", expiry_date: "", holding_status: "" };
		if (!row.item_code) return Object.assign(row, clear) && frm.refresh_field("holdings");
		if (row.__from_holding === row.item_code) return;
		const others = (frm.doc.holdings || []).filter((d) => d.name !== cdn).map((d) => d.ppe_assignment_item).filter(Boolean);
		upande_ppe.held_items
			.pick({ employee: frm.doc.employee, employee_name: frm.doc.employee_name, item_code: row.item_code, statuses: INSPECTABLE, exclude: others })
			.then((h) => {
				if (!h) return frappe.model.set_value(cdt, cdn, "item_code", "");
				row.__from_holding = h.item_code;
				Object.assign(row, {
					ppe_assignment: h.ppe_assignment,
					ppe_assignment_item: h.ppe_assignment_item,
					item_name: h.item_name,
					qty: h.qty,
					issue_date: h.issue_date,
					expiry_date: h.expiry_date,
					holding_status: h.holding_status,
				});
				frm.refresh_field("holdings");
			});
	},

	condition(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		const action = SUGGESTED_ACTION[row.condition];
		if (action) frappe.model.set_value(cdt, cdn, "action", action);
		if (row.condition === "Not Presented" && upande_ppe.get_reason("Lost")) {
			frappe.model.set_value(cdt, cdn, "replacement_reason", "Lost");
		}
		frm.events.update_standard_outcome(frm);
	},

	action(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		// Unfit items go to disposal unless the employee could not present them
		frappe.model.set_value(cdt, cdn, "mark_for_disposal", row.action === "Replace" && row.condition !== "Not Presented" ? 1 : 0);
		if (row.action !== "Replace") frappe.model.set_value(cdt, cdn, "replacement_reason", "");
		frm.events.update_standard_outcome(frm);
	},
});
