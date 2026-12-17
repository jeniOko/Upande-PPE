// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

const ASSIGNMENT_METHOD = "upande_ppe.ppe_management.doctype.ppe_assignment.ppe_assignment";

frappe.ui.form.on("PPE Assignment", {
	// Accounting Dimensions: company defaults and filters, as on ERPNext's own forms
	setup_dimensions(frm) {
		erpnext.accounts?.dimensions?.setup_dimension_filters(frm, frm.doctype);
	},

	company(frm) {
		erpnext.accounts?.dimensions?.update_dimension(frm, frm.doctype);
	},

	setup(frm) {
		upande_ppe.set_ppe_item_query(frm, "items");
		frm.set_query("employee", () => ({ filters: { status: "Active" } }));
		frm.set_query("issue_warehouse", () => ({ filters: { company: frm.doc.company, is_group: 0 } }));
		frm.set_query("warehouse", "items", () => ({ filters: { company: frm.doc.company, is_group: 0 } }));
		frm.set_query("cost_center", () => ({ filters: { company: frm.doc.company, is_group: 0 } }));
		frm.set_query("ppe_approver", () => ({
			query: "upande_ppe.ppe_management.approvers.get_ppe_approvers",
			filters: { employee: frm.doc.cover_for === "Visitor" ? frm.doc.host_employee : frm.doc.employee, doctype: frm.doc.doctype },
		}));
		frm.get_field("items").grid.set_column_disp?.("template_item", false);
		// Warehouse column only when lines may come from different warehouses. Set on the meta
		// before the grid draws, so its header and rows agree.
		const wh = frappe.meta.get_docfield("PPE Assignment Item", "warehouse");
		if (wh) wh.hidden = upande_ppe.settings().warehouse_per_item_row ? 0 : 1;
		// Entitlement kits and disposable kits (a disposable kit fills disposable lines only)
		frm.set_query("ppe_kit", () => ({ filters: { company: frm.doc.company, enabled: 1 } }));
	},

	onload(frm) {
		frm.events.setup_dimensions(frm);
		upande_ppe.setup_reason_field(frm, "replacement_reason", "items");
	},

	is_opening(frm) {
		frm.refresh();
	},

	refresh(frm) {
		frm.__saved_kit = frm.doc.ppe_kit;
		// Visitors are offered only when PPE Settings allow them (a saved visitor cover keeps its value)
		const visitors = upande_ppe.settings().allow_visitor_covers || frm.doc.cover_for === "Visitor";
		// Blank first, so the user chooses who the cover is for
		frm.set_df_property("cover_for", "options", visitors ? ["", "Employee", "Visitor"] : ["", "Employee"]);
		upande_ppe.setup_reason_field(frm, "replacement_reason", "items");
		frm.events.render_approval_summary(frm);
		frm.events.set_indicators(frm);
		frm.events.setup_approval(frm);
		frm.events.add_buttons(frm);
		frm.events.size_button(frm);
		upande_ppe.charges.refresh(frm);
		frm.events.render_journey(frm);

		const timing = upande_ppe.settings().acknowledgement_timing;
		frm.set_df_property(
			"acknowledgement_method",
			"options",
			["", "Printed and Signed", "On-screen Signature"]
				.concat(upande_ppe.settings().enable_biometric_acknowledgement ? ["Biometric"] : [])
				.join("\n")
		);
		frm.events.setup_policy(frm);
		if (frm.doc.docstatus === 1 && frm.doc.acknowledgement_status === "Pending" && timing === "Before Issue") {
			frm.set_intro(__("Acknowledgement is required before the store can issue this PPE."), "orange");
		}
	},

	// A visitor's cover: approver and cost center follow the host employee
	cover_for(frm) {
		frm.events.setup_approval(frm);
		if (frm.doc.cover_for === "Visitor") {
			// Company is fetched from Employee; clearing the employee must not clear it
			const company = frm.doc.company;
			frm.set_value("employee", "").then(() => {
				if (company && !frm.doc.company) frm.set_value("company", company);
			});
			if (frm.doc.host_employee) frm.events.host_employee(frm);
		} else {
			frm.set_value({ host_employee: "", visitor_name: "" });
		}
	},

	// Customer / Supplier / Prospect: pick the record and its name fills in; Other: type the name
	visitor_type(frm) {
		frm.set_value({ visitor_party: "", visitor_name: "" });
	},

	visitor_party(frm) {
		const field = { Customer: "customer_name", Supplier: "supplier_name", Prospect: "company_name" }[frm.doc.visitor_type];
		if (!frm.doc.visitor_party || !field) return;
		frappe.db
			.get_value(frm.doc.visitor_type, frm.doc.visitor_party, field)
			.then(({ message }) => frm.set_value("visitor_name", (message && message[field]) || frm.doc.visitor_party));
	},

	// The approver is chosen by the user from those offered, never filled in for them; a new
	// employee (or host) has other approvers, so the choice is cleared
	host_employee(frm) {
		if (frm.doc.cover_for === "Visitor" && frm.doc.docstatus === 0 && frm.doc.ppe_approver) frm.set_value("ppe_approver", "");
	},

	employee(frm) {
		if (frm.doc.docstatus === 0 && frm.doc.ppe_approver && frm.doc.cover_for !== "Visitor") frm.set_value("ppe_approver", "");
		if (!frm.doc.employee) return;
		if (frm.doc.assignment_type === "Initial Issue") {
			frm.events.get_kit_items(frm);
		} else if (frm.doc.assignment_type === "Replacement") {
			frm.events.get_current_holdings(frm);
		}
	},

	issue_warehouse(frm) {
		// Like ERPNext's Set Warehouse: the header warehouse applies to every line
		if (!frm.doc.issue_warehouse) return;
		(frm.doc.items || []).forEach((d) => frappe.model.set_value(d.doctype, d.name, "warehouse", frm.doc.issue_warehouse));
	},

	// A kit picked on the form: fills the lines on a new request; on a saved one it is a logged
	// change with a reason (the old kit comes back if cancelled)
	ppe_kit(frm) {
		const kit = frm.doc.ppe_kit;
		const previous = frm.__saved_kit;
		if (!kit || kit === previous || frm.doc.docstatus !== 0) return;
		if (frm.is_new()) return frm.events.get_kit_items(frm, kit);
		frm.events.change_kit(frm, kit, () => frm.set_value("ppe_kit", previous || ""));
	},

	approval_status(frm) {
		frm.toolbar.set_primary_action(true); // Submit appears for the approver once decided
	},

	// Choosing or clearing the approver switches between the approver's decision and plain Submit
	ppe_approver(frm) {
		frm.events.setup_approval(frm);
	},

	// Approved: if the store request could not be made, ask for what it needs straight away
	on_submit(frm) {
		if (frm.doc.approval_status !== "Approved") return;
		frappe.xcall(`${ASSIGNMENT_METHOD}.get_request_followup`, { name: frm.doc.name }).then((r) => {
			if (r?.request_fields?.length) frm.events.request_fields_dialog(frm, r.request_fields);
			else if (r?.request_error) {
				frappe.msgprint({
					title: __("Approved, but the Material Request Was Not Created"),
					message: __("{0}<br><br>Fix it, then use Create > Material Request.", [frappe.utils.escape_html(r.request_error)]),
					indicator: "orange",
				});
			}
		});
	},

		assignment_type(frm) {
		// A replacement lists the items being replaced, not a kit
		if (frm.doc.assignment_type === "Replacement" && frm.doc.ppe_kit) frm.set_value("ppe_kit", "");
		// The type is chosen first now: an Initial Issue for an employee already picked gets the kit
		if (frm.is_new() && frm.doc.employee && frm.doc.assignment_type === "Initial Issue" && !(frm.doc.items || []).some((d) => d.item_code)) {
			frm.events.get_kit_items(frm);
		}
		if (frm.doc.employee && frm.doc.assignment_type === "Replacement" && !frm.doc.items?.length) {
			frm.events.get_current_holdings(frm);
		}
	},

	refresh_available_qty(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (!row.item_code || !row.warehouse) return;
		frappe
			.xcall(`${ASSIGNMENT_METHOD}.get_available_qty`, { item_code: row.item_code, warehouse: row.warehouse })
			.then((qty) => frappe.model.set_value(cdt, cdn, "actual_qty", qty));
	},

	// ── approval (HRMS leave-approver pattern) ─────────────────────────────

	setup_approval(frm) {
		const doc = frm.doc;
		const is_approver = doc.ppe_approver === frappe.session.user;

		// As on Leave Application: the PPE Approver Submits once Approval Status is decided, even
		// before saving; everyone else only saves. Opening entries keep Frappe's own rule. Set on
		// every refresh: the form object is reused across documents.
		const frappe_can_submit = Object.getPrototypeOf(frm.toolbar).can_submit.bind(frm.toolbar);
		// A visitor's cover needs no approval when PPE Settings say so: plain Submit, as an opening entry
		const visitor_without_approval = () =>
			frm.doc.assignment_type === "Temporary Cover" &&
			frm.doc.cover_for === "Visitor" &&
			!upande_ppe.settings().visitor_cover_approval;
		// PPE Approver not mandatory (PPE Settings) and none on the request: Submit approves it
		const without_approver = () =>
			frm.doc.is_opening !== "Yes" && !frm.doc.ppe_approver && !upande_ppe.settings().ppe_approver_mandatory;
		const no_approval = () => frm.doc.is_opening === "Yes" || visitor_without_approval() || without_approver();
		frm.toolbar.can_submit = () =>
			no_approval()
				? frappe_can_submit()
				: frm.doc.docstatus === 0 &&
				  !frm.doc.__islocal &&
				  frm.doc.ppe_approver === frappe.session.user &&
				  ["Approved", "Rejected"].includes(frm.doc.approval_status);
		frm.toolbar.set_primary_action(true);

		if (visitor_without_approval() && doc.is_opening !== "Yes") {
			frm.toggle_display(["approval_section", "ppe_approver", "approval_status", "approver_remarks"], false);
			if (doc.docstatus === 0 && !frm.is_new()) {
				frm.set_intro(__("Visitor PPE needs no approval (PPE Settings): Submit to issue it."), "blue");
			}
			return;
		}
		if (without_approver() && doc.docstatus === 0) {
			// The approver can still be chosen; then the request goes to them as usual
			frm.toggle_display(["approval_section", "ppe_approver"], true);
			frm.toggle_display(["approval_status", "approver_remarks"], false);
			if (!frm.is_new()) {
				frm.set_intro(
					__("No PPE Approver is needed (PPE Settings): Submit to approve this request. Choose a PPE Approver instead if it should go to someone first."),
					"blue"
				);
			}
			return;
		}
		frm.toggle_display(["approval_section", "ppe_approver", "approval_status"], true);

		if (doc.is_opening === "Yes") {
			// Recorded, not requested: no approver; Submit records the holdings
			frm.toggle_display(["approval_section", "ppe_approver", "approval_status", "approver_remarks"], false);
			if (doc.docstatus === 0) {
				frm.set_intro(
					__("Opening entry: PPE the employee already has, issued before this system. Enter each item's real Issue Date (and rate if known), then Submit. No approval, store request or stock movement."),
					"blue"
				);
			} else if (doc.docstatus === 1) {
				frm.set_intro(__("Opening entry: holdings recorded from before this system."), "blue");
			}
			return;
		}

		// Only the PPE Approver can set the decision and the remarks
		const can_decide = is_approver && doc.docstatus === 0 && !frm.is_new();
		frm.set_df_property("approval_status", "read_only", can_decide ? 0 : 1);
		frm.set_df_property("approver_remarks", "read_only", can_decide ? 0 : 1);

		if (doc.docstatus === 1 && doc.approval_status === "Rejected") {
			frm.set_intro(
				__("Rejected by {0}: {1}", [
					frappe.utils.escape_html(doc.ppe_approver_name || doc.ppe_approver),
					frappe.utils.escape_html(doc.approver_remarks || ""),
				]),
				"red"
			);
		}
		if (doc.docstatus !== 0 || frm.is_new()) return;

		if (!doc.ppe_approver) {
			frm.set_intro(
				__("Choose the PPE Approver who should decide this request (PPE Settings make one mandatory). They can then approve and Submit."),
				"orange"
			);
			return;
		}
		if (!is_approver) {
			frm.set_intro(__("Waiting for {0} to approve.", [frappe.utils.escape_html(doc.ppe_approver_name || doc.ppe_approver)]), "blue");
			return;
		}
		const unsized = doc.__onload?.unsized_rows || [];
		if (unsized.length) {
			frm.set_intro(
				__("Waiting for the requester to choose sizes: {0}", [unsized.map(frappe.utils.escape_html).join(", ")]),
				"orange"
			);
			return;
		}
		frm.set_intro(
			__("You are the PPE Approver: set Approval Status to Approved, or Rejected with a Rejection Reason, then Submit."),
			"blue"
		);
	},

	// ── header indicators ──────────────────────────────────────────────────

	setup_policy(frm) {
		// The policy can change until the employee has acknowledged it
		frm.set_df_property(
			"policy",
			"read_only",
			frm.doc.docstatus === 2 || frm.doc.acknowledgement_status === "Acknowledged" ? 1 : 0
		);
		// HR policies only (HRMS adds the HR tick to Terms and Conditions)
		frm.set_query("policy", () => ({ filters: { disabled: 0, hr: 1 } }));
		// Room to read the whole policy
		frm.get_field("policy_terms")
			?.$wrapper.find(".ql-editor, .like-disabled-input, .control-value")
			.css({ "min-height": "320px", "max-height": "70vh", overflow: "auto" });
	},

	set_indicators(frm) {
		if (frm.doc.docstatus !== 1 || frm.doc.approval_status === "Rejected") return;
		const ack = frm.doc.acknowledgement_status;
		const ack_color = { Pending: "orange", Acknowledged: "green", Refused: "red" }[ack];
		frm.dashboard.add_indicator(__("Acknowledgement: {0}", [__(ack)]), ack_color);
		if (frm.doc.cover_status) {
			const cover_color = { "On Cover": "orange", Returned: "green", "Kept by Employee": "blue" }[frm.doc.cover_status];
			frm.dashboard.add_indicator(__("Temporary Cover: {0}", [__(frm.doc.cover_status)]), cover_color);
		}
		if (frm.doc.total_issued_value) {
			frm.dashboard.add_indicator(
				__("Issued value: {0}", [format_currency(frm.doc.total_issued_value, frm.doc.currency)]),
				"blue"
			);
		}
	},

	// ── approver summary ───────────────────────────────────────────────────

	// What the approver should look at: one table, only the lines that need a look
	render_approval_summary(frm) {
		const field = frm.get_field("approval_summary");
		if (!field) return;
		const items = frm.doc.items || [];
		if (!items.length || frm.is_new() || frm.doc.approval_status === "Rejected") {
			field.$wrapper.empty();
			return;
		}
		const esc = (v) => frappe.utils.escape_html(v ?? "");
		const flagged = items.filter((d) => d.over_entitlement || d.early_replacement || d.applicable_to_cost_recovery);
		if (!flagged.length) {
			field.$wrapper.html(
				frm.doc.docstatus === 0
					? `<div class="ppe-flags ppe-flags-ok">${__("Within the employee's kit. No early replacements and nothing chargeable.")}</div>`
					: ""
			);
			return;
		}
		const n = (v) => `${flt(v)}`;
		const note = (d) => {
			const out = [];
			if (d.over_entitlement) {
				out.push(
					d.entitled_qty
						? `<span class="ppe-over">${__("Over by {0}", [n(flt(d.held_qty) + flt(d.qty) - flt(d.entitled_qty))])}</span>`
						: `<span class="ppe-over">${__("Not in kit")}</span>`
				);
			}
			if (d.early_replacement) out.push(upande_ppe.pill(__("Early: {0}% of life", [flt(d.life_used_percent, 0)]), "yellow"));
			if (d.applicable_to_cost_recovery) out.push(upande_ppe.pill(__("May be charged"), "red"));
			return out.join(" ");
		};
		const rows = flagged
			.map(
				(d) => `<tr>
					<td class="ppe-item">${esc(upande_ppe.item_label(d.item_code, d.item_name))}${d.size ? ` <span class="text-muted">· ${esc(d.size)}</span>` : ""}</td>
					<td class="num">${n(d.qty)}</td>
					<td class="num">${n(d.held_qty)}</td>
					<td class="num strong">${n(flt(d.held_qty) + flt(d.qty))}</td>
					<td class="num">${d.entitled_qty ? n(d.entitled_qty) : "—"}</td>
					<td>${note(d)}</td>
				</tr>`
			)
			.join("");
		const hints = [];
		if (flagged.some((d) => d.over_entitlement)) {
			hints.push(__("Would Hold = Already Holds + Requested. Over the kit: for a worn, lost or damaged item, raise a Replacement instead."));
		}
		if (flagged.some((d) => d.applicable_to_cost_recovery)) {
			hints.push(__("May be charged: the reason allows cost recovery, after a show-cause."));
		}
		field.$wrapper.html(`
			<div class="ppe-flags">
				<div class="ppe-flags-title">${__("Check before approving")}
					<span class="ppe-flags-count">${__("{0} of {1} lines", [flagged.length, items.length])}</span>
				</div>
				<div class="ppe-flags-card">
					<table class="ppe-flags-table">
						<colgroup><col><col style="width:12%"><col style="width:14%"><col style="width:13%"><col style="width:12%"><col style="width:20%"></colgroup>
						<thead><tr>
							<th>${__("Item")}</th><th class="num">${__("Requested")}</th><th class="num">${__("Already Holds")}</th>
							<th class="num">${__("Would Hold")}</th><th class="num">${__("Kit Allows")}</th><th>${__("Note")}</th>
						</tr></thead>
						<tbody>${rows}</tbody>
					</table>
				</div>
				${hints.map((h) => `<div class="ppe-flags-hint">${esc(h)}</div>`).join("")}
			</div>`);
	},

	// ── buttons ────────────────────────────────────────────────────────────

	add_buttons(frm) {
		const doc = frm.doc;
		if (doc.docstatus === 0) {
			if (doc.employee) {
				const replacement = doc.assignment_type === "Replacement";
				// Before the first save the matched kit fills the lines; after it, Change Kit (logged)
				if (!replacement && frm.is_new()) {
					frm.add_custom_button(__("Kit Items"), () => frm.events.get_kit_items(frm), __("Get"));
				}
				frm.add_custom_button(__("Current Holdings to Replace"), () => frm.events.get_current_holdings(frm), __("Get"));
				if (!replacement) {
					frm.add_custom_button(__("Disposable Kit"), () => frm.events.add_disposable_kit(frm), __("Get"));
				}
				if (!frm.is_new() && doc.ppe_kit) {
					frm.add_custom_button(__("Use Alternative"), () => frm.events.use_alternative(frm), __("Actions"));
				}
			}
			return;
		}
		if (doc.docstatus !== 1 || doc.approval_status === "Rejected") return;

		// Status menu, as on a Purchase Order
		if (!doc.is_opening || doc.is_opening === "No") {
			const st = __("Status");
			const method = `${ASSIGNMENT_METHOD}.update_assignment_status`;
			const pending = (doc.items || []).some((d) => flt(d.qty) > flt(d.issued_qty));
			if (doc.manually_closed) {
				frm.add_custom_button(__("Re-open"), () => upande_ppe.status_action(frm, method, "Re-open"), st);
			} else {
				if (doc.on_hold) frm.add_custom_button(__("Resume"), () => upande_ppe.status_action(frm, method, "Resume"), st);
				else if (pending) frm.add_custom_button(__("Hold"), () => upande_ppe.status_action(frm, method, "Hold", true), st);
				frm.add_custom_button(__("Close"), () => upande_ppe.status_action(frm, method, "Close", true), st);
			}
			if (doc.on_hold || doc.manually_closed) {
				frm.set_intro(
					__("{0}: {1}", [__(doc.on_hold ? "On hold" : "Closed"), frappe.utils.escape_html(doc.status_reason || "")]) +
						" " +
						__("Nothing more is issued until it is {0}; returns still work.", [doc.on_hold ? __("resumed") : __("re-opened")]),
					"orange"
				);
			}
		}

		if (doc.__onload?.can_create_request && frappe.model.can_create("Material Request")) {
			frm.add_custom_button(__("Material Request"), () => frm.events.create_material_request(frm), __("Create"));
			frm.set_intro(__("There is no Material Request for this approved request yet. Use Create > Material Request."), "orange");
		}

		const drafts = doc.__onload?.draft_requests || [];
		if (drafts.length) {
			frm.set_intro(
				__("{0} is still a draft. The store can issue once it is submitted.", [drafts.join(", ")]),
				"orange"
			);
			if (doc.ppe_approver === frappe.session.user || frappe.model.can_submit("Material Request")) {
				frm.add_custom_button(__("Submit Material Request"), () =>
					frappe
						.xcall(`${ASSIGNMENT_METHOD}.submit_material_requests`, { name: doc.name })
						.then((names) => {
							frappe.show_alert({ message: __("Submitted {0}", [names.join(", ")]), indicator: "green" });
							frm.reload_doc();
						})
				).addClass("btn-primary");
			}
		}

		if (
			doc.is_opening !== "Yes" &&
			["Approved", "Partly Issued"].includes(doc.status) &&
			doc.material_request &&
			!drafts.includes(doc.material_request) &&
			frappe.model.can_create("Stock Entry")
		) {
			frm.add_custom_button(
				__("Issue PPE (Stock Entry)"),
				() => {
					frappe
						.xcall(`${ASSIGNMENT_METHOD}.make_ppe_issue_from_assignment`, { name: doc.name })
						.then((se) => {
							const d = frappe.model.sync(se)[0];
							frappe.set_route("Form", d.doctype, d.name);
						});
				},
				__("Create")
			);
		}
		frm.events.add_view_buttons(frm);

		// Old items can be collected before or after the new PPE is issued, once approved
		if (
			doc.docstatus === 1 &&
			doc.approval_status !== "Rejected" &&
			(doc.items || []).some((d) => d.replaces && !d.old_item_returned)
		) {
			frm.add_custom_button(__("Return of Old PPE"), () => frm.events.receive_returned(frm), __("Create"));
		}

		const unissued = (doc.items || []).filter((d) => !flt(d.issued_qty));
		if (doc.approval_status === "Approved" && unissued.length) {
			frm.add_custom_button(__("Change Size"), () => frm.events.change_size(frm), __("Actions"));
			if (doc.ppe_kit) {
				frm.add_custom_button(__("Use Alternative"), () => frm.events.use_alternative(frm), __("Actions"));
			}
		}

		if (doc.assignment_type === "Temporary Cover" && doc.cover_status === "On Cover") {
			frm.events.add_cover_buttons(frm);
		}

		// Acknowledgement: its own dropdown, like Create and View
		if (doc.acknowledgement_status && doc.acknowledgement_status !== "Not Required") {
			const ack = __("Acknowledgement");
			if (["Pending", "Refused"].includes(doc.acknowledgement_status)) {
				frm.add_custom_button(__("Record Response"), () => frm.events.acknowledge(frm), ack);
			}
			frm.add_custom_button(__("Print Form"), () => upande_ppe.open_print(frm, "PPE Issue Acknowledgement"), ack);
			frm.add_custom_button(__("Email Form"), () => upande_ppe.email_form(frm, "PPE Issue Acknowledgement"), ack);
		}

		if ((doc.items || []).some((d) => ["In Use", "Due for Replacement", "Expired"].includes(d.holding_status))) {
			frm.add_custom_button(__("Inspection"), () => frm.events.new_inspection(frm), __("Create"));
			frm.add_custom_button(
				__("Replacement"),
				() => {
					frappe.new_doc("PPE Assignment", {
						employee: doc.employee,
						assignment_type: "Replacement",
					});
				},
				__("Create")
			);
		}
	},

	// A temporary cover is expected back by its Return By date
	add_cover_buttons(frm) {
		const doc = frm.doc;
		const esc = frappe.utils.escape_html;
		const who = doc.cover_for === "Visitor" ? __("the visitor {0}", [esc(doc.visitor_name || "")]) : __("the employee");
		const due = doc.cover_return_date;
		const overdue = due && frappe.datetime.get_diff(frappe.datetime.get_today(), due) > 0;
		const repair =
			doc.source_doctype === "PPE Repair" && doc.source_name
				? " " +
				  __("Lent while the employee's own item is in repair ({0}).", [
						`<a href="/app/ppe-repair/${encodeURIComponent(doc.source_name)}">${esc(doc.source_name)}</a>`,
				  ])
				: "";
		frm.set_intro(
			(overdue
				? __("Temporary cover with {0} was due back on {1}.", [who, frappe.datetime.str_to_user(due)])
				: __("Temporary cover with {0}, due back by {1}.", [who, due ? frappe.datetime.str_to_user(due) : "—"])) + repair,
			overdue ? "red" : "orange"
		);
		const act = (method, title, label, reqd) =>
			frappe.prompt(
				{ fieldtype: "Small Text", fieldname: "remarks", label: reqd ? __("What happened") : __("Remarks"), reqd: reqd ? 1 : 0 },
				(v) =>
					frappe
						.xcall(`${ASSIGNMENT_METHOD}.${method}`, { name: doc.name, remarks: v.remarks })
						.then(() => frm.reload_doc()),
				title,
				label
			);
		frm.add_custom_button(__("Return Cover to Store"), () =>
			act("return_temporary_cover", __("Return Temporary Cover"), __("Return"))
		).addClass("btn-primary");
		const group = __("Actions");
		if (doc.cover_for !== "Visitor") {
			frm.add_custom_button(
				__("Employee Keeps It"),
				() =>
					frappe.confirm(
						__("Only when it has been agreed: the cover stays with the employee and this becomes an Additional Issue. Continue?"),
						() => act("keep_temporary_cover", __("Keep as Additional Issue"), __("Keep"))
					),
				group
			);
		}
		frm.add_custom_button(
			__("Not Returned"),
			() => act("cover_not_returned", __("Cover Not Returned"), __("Mark Not Returned"), true),
			group
		);
	},

	// Quick reports, as ERPNext's View menu on a Stock Entry
	add_view_buttons(frm) {
		const doc = frm.doc;
		const view = __("View");
		if (!doc.employee) return; // a visitor's cover has no employee reports
		const open_report = (report, options) => upande_ppe.preview_report(report, options, `${__(report)} · ${doc.employee_name}`);
		const year_ago = frappe.datetime.add_months(frappe.datetime.get_today(), -12);
		frm.add_custom_button(__("Employee PPE Holdings"), () => open_report("Employee PPE Holdings", { company: doc.company, employee: doc.employee }), view);
		frm.add_custom_button(
			__("Inspection Schedule"),
			() =>
				open_report("PPE Inspection Schedule", {
					company: doc.company,
					employee: doc.employee,
					from_date: doc.posting_date,
					to_date: frappe.datetime.add_months(frappe.datetime.get_today(), 12),
				}),
			view
		);
		frm.add_custom_button(__("PPE Cost"), () => open_report("PPE Cost", { company: doc.company, employee: doc.employee, from_date: year_ago, group_by: "Item" }), view);
		frm.add_custom_button(__("Audit Log"), () => open_report("PPE Audit Log", { ppe_assignment: doc.name, from_date: doc.posting_date }), view);
	},

	// Connections tab: where the request is. The step-by-step record is Frappe's Activity
	// below and View > Audit Log.
	render_journey(frm) {
		const field = frm.get_field("activity_html");
		if (!field || frm.is_new()) return;
		const esc = frappe.utils.escape_html;
		const when = (ts) => (ts ? frappe.datetime.str_to_user(ts).split(" ")[0] : "");
		frappe.xcall(`${ASSIGNMENT_METHOD}.get_journey`, { name: frm.doc.name }).then((j) => {
			const icon = { done: "✓", failed: "✕", skipped: "–", current: "•", pending: "" };
			const track = (steps) =>
				`<div class="ppe-track">${steps
					.map(
						(s) => `<div class="ppe-step ${s.state}">
							<div class="ppe-step-dot">${icon[s.state] || ""}</div>
							<div class="ppe-step-label">${esc(s.label)}</div>
							${s.at ? `<div class="ppe-step-meta">${when(s.at)}${s.by ? " · " + esc(s.by) : ""}</div>` : ""}
							${s.detail ? `<div class="ppe-step-meta">${esc(String(s.detail))}</div>` : ""}
						</div>`
					)
					.join("")}</div>`;

			let html = track(j.steps);
			if (j.charge) {
				const c = j.charge;
				html += `<div class="ppe-journey-sub">
					<div class="ppe-journey-title">${__("Cost Recovery")} · ${format_currency(c.amount)}
						${c.closed_as ? upande_ppe.pill(c.closed_as, "gray") : c.outstanding ? `<span class="text-muted">· ${__("{0} outstanding", [format_currency(c.outstanding)])}</span>` : ""}
					</div>${c.closed_as ? "" : track(c.steps)}</div>`;
			}

			field.$wrapper.html(`<div class="ppe-journey">${html}</div>`);
		});
	},

	create_material_request(frm, values) {
		frappe
			.xcall(`${ASSIGNMENT_METHOD}.create_material_request`, { name: frm.doc.name, values: values || {} })
			.then((r) => {
				if (r.request_fields?.length) return frm.events.request_fields_dialog(frm, r.request_fields, values);
				frappe.show_alert({ message: __("Material Request {0} created", [r.material_request]), indicator: "green" });
				frm.reload_doc();
			});
	},

	// The Material Request has required fields PPE cannot fill (often from another app or a
	// customisation): ask for them, then create it
	request_fields_dialog(frm, fields, given) {
		const d = new frappe.ui.Dialog({
			title: __("Material Request: Fields Needed"),
			fields: [
				{
					fieldtype: "HTML",
					options: `<div class="text-muted small">${__(
						"The request was not created because these required fields are empty. Fill them in to create it. Fields marked Lines apply to every line."
					)}</div>`,
				},
				...fields.map((f) => ({
					fieldtype: ["Link", "Select", "Date", "Datetime", "Data", "Int", "Float", "Currency", "Check", "Small Text", "Text"].includes(f.fieldtype)
						? f.fieldtype
						: "Data",
					fieldname: f.fieldname.replace(".", "__"),
					label: f.label,
					options: f.options,
					reqd: 1,
				})),
			],
			primary_action_label: __("Create Material Request"),
			primary_action(v) {
				const values = Object.assign({}, given || {});
				Object.entries(v).forEach(([k, val]) => (values[k.replace("__", ".")] = val));
				d.hide();
				frm.events.create_material_request(frm, values);
			},
		});
		d.show();
	},

	// Swap a line for an alternative the employee's kit allows (or back to the kit item)
	use_alternative(frm) {
		if (frm.is_dirty()) return frappe.msgprint(__("Save your changes first."));
		frappe.xcall(`${ASSIGNMENT_METHOD}.get_alternative_lines`, { name: frm.doc.name }).then((lines) => {
			if (!lines.length) {
				frappe.msgprint(__("The kit lists no alternatives for the items still to be issued."), __("Use Alternative"));
				return;
			}
			const options = (row) =>
				((lines.find((l) => l.name === row) || {}).choices || []).map((c) => ({
					value: c.item_code,
					label: `${upande_ppe.item_label(c.item_code, c.item_name)}${c.is_alternative ? "" : " · " + __("kit item")}`,
				}));
			const d = new frappe.ui.Dialog({
				title: __("Use Alternative"),
				fields: [
					{
						fieldtype: "Select",
						fieldname: "row",
						label: __("Line"),
						reqd: 1,
						options: lines.map((l) => ({ value: l.name, label: `${l.idx}. ${upande_ppe.item_label(l.item_code, l.item_name)}` })),
						default: lines[0].name,
						change: () => {
							const row = d && d.get_value("row");
							if (!row) return;
							const field = d.get_field("item_code");
							field.df.options = options(row);
							field.refresh();
							d.set_value("item_code", (options(row)[0] || {}).value || "");
						},
					},
					{
						fieldtype: "Select",
						fieldname: "item_code",
						label: __("Issue Instead"),
						reqd: 1,
						options: options(lines[0].name),
						default: (options(lines[0].name)[0] || {}).value,
					},
					{ fieldtype: "Small Text", fieldname: "reason", label: __("Why"), placeholder: __("e.g. The kit item is out of stock") },
					{
						fieldtype: "HTML",
						options: `<div class="text-muted small">${__(
							"Only alternatives set on the PPE Kit are offered. An alternative counts as the kit item, so it needs no new approval; the change is logged."
						)}</div>`,
					},
				],
				primary_action_label: __("Use"),
				primary_action(v) {
					frappe
						.xcall(`${ASSIGNMENT_METHOD}.use_alternative`, { name: frm.doc.name, row: v.row, item_code: v.item_code, reason: v.reason })
						.then(() => {
							d.hide();
							frappe.show_alert({ message: __("Alternative set"), indicator: "green" });
							frm.reload_doc();
						});
				},
			});
			d.show();
		});
	},

	change_size(frm) {
		frappe.xcall(`${ASSIGNMENT_METHOD}.get_resizable_lines`, { name: frm.doc.name }).then((lines) => {
			if (!lines.length) {
				frappe.msgprint(__("None of the items still to be issued comes in other sizes."), __("Change Size"));
				return;
			}
			const size_options = (row) =>
				((lines.find((l) => l.name === row) || {}).sizes || []).map((s) => ({
					value: s.name,
					label: `${s.size || s.item_name} (${s.name}) · ${__("{0} in stock", [flt(s.actual_qty)])}`,
				}));
			const best_size = (row) => {
				const sizes = (lines.find((l) => l.name === row) || {}).sizes || [];
				return (sizes.find((s) => flt(s.actual_qty) > 0) || sizes[0] || {}).name || "";
			};
			const d = new frappe.ui.Dialog({
				title: __("Change Size"),
				fields: [
					{
						fieldtype: "Select",
						fieldname: "row",
						label: __("Item"),
						reqd: 1,
						options: lines.map((l) => ({ value: l.name, label: `${l.idx}. ${upande_ppe.item_label(l.item_code, l.item_name)}` })),
						default: lines[0].name,
						change: () => {
							const row = d && d.get_value("row");
							if (!row) return;
							const field = d.get_field("item_code");
							field.df.options = size_options(row);
							field.refresh();
							d.set_value("item_code", best_size(row));
						},
					},
					{
						fieldtype: "Select",
						fieldname: "item_code",
						label: __("New Size"),
						reqd: 1,
						options: size_options(lines[0].name),
						default: best_size(lines[0].name),
					},
					{ fieldtype: "Small Text", fieldname: "reason", label: __("Why"), placeholder: __("e.g. Too tight when tried at the store") },
					{
						fieldtype: "HTML",
						options: `<div class="text-muted small">${__(
							"Another size of the same approved item needs no new approval. The change is logged; a different item still needs a new request."
						)}</div>`,
					},
				],
				primary_action_label: __("Change"),
				primary_action(v) {
					frappe
						.xcall(`${ASSIGNMENT_METHOD}.change_size`, { name: frm.doc.name, row: v.row, item_code: v.item_code, reason: v.reason })
						.then(() => {
							d.hide();
							frappe.show_alert({ message: __("Size changed"), indicator: "green" });
							frm.reload_doc();
						});
				},
			});
			d.show();
		});
	},

	return_ppe(frm, rows) {
		const refused = frm.doc.acknowledgement_status === "Refused";
		frappe
			.xcall("upande_ppe.ppe_management.utils.get_return_warehouses", { company: frm.doc.company })
			.then((defaults) => {
				const default_warehouse = (r, outcome) =>
					outcome === "Send for Disposal"
						? defaults.disposal_warehouse
						: r.warehouse || frm.doc.issue_warehouse || defaults.issue_warehouse;
				const data = rows.map((r) => {
					const outstanding = flt(r.issued_qty) - flt(r.returned_qty);
					return {
						ppe_assignment_item: r.name,
						item_name: r.item_name,
						with_employee: outstanding,
						qty: refused ? outstanding : 0,
						outcome: "Return to Store",
						warehouse: default_warehouse(r, "Return to Store"),
						issued_from: r.warehouse || frm.doc.issue_warehouse,
					};
				});
				const d = new frappe.ui.Dialog({
					title: __("Return PPE"),
					size: "extra-large",
					fields: [
						{
							fieldtype: "Select",
							fieldname: "reason",
							label: __("Reason"),
							reqd: 1,
							default: refused ? "Refused to Acknowledge" : "",
							options: [
								"",
								"Refused to Acknowledge",
								"No Longer Needed",
								"Role or Department Change",
								"Wrong Size or Fit",
								"Surplus",
								"Damaged or Unusable",
								"Other",
							],
						},
						{
							fieldtype: "HTML",
							options: `<div class="text-muted small">${__(
								"Set the quantity coming back on each item; less than what the employee has is a partial return and the rest stays with them. Leave 0 to skip an item. The warehouse starts as the one it was issued from. Serial Nos: only when serial numbers were recorded and just some of the units come back, say which (one per line or comma separated)."
							)}</div>`,
						},
						{
							fieldtype: "Table",
							fieldname: "items",
							label: __("Items"),
							cannot_add_rows: true,
							cannot_delete_rows: true,
							in_place_edit: true,
							data,
							fields: [
								{ fieldtype: "Data", fieldname: "item_name", label: __("Item"), read_only: 1, in_list_view: 1, columns: 2 },
								{ fieldtype: "Float", fieldname: "with_employee", label: __("With Employee"), read_only: 1, in_list_view: 1, columns: 1 },
								{ fieldtype: "Float", fieldname: "qty", label: __("Return Qty"), in_list_view: 1, columns: 1 },
								{ fieldtype: "Data", fieldname: "serial_nos", label: __("Serial Nos"), in_list_view: 1, columns: 1 },
								{
									fieldtype: "Select",
									fieldname: "outcome",
									label: __("Goes To"),
									options: ["Return to Store", "Send for Disposal"],
									in_list_view: 1,
									columns: 1,
									change() {
										const row = this.doc;
										if (!row) return;
										row.warehouse = default_warehouse({ warehouse: row.issued_from }, row.outcome);
										d.fields_dict.items.grid.refresh();
									},
								},
								{
									fieldtype: "Link",
									fieldname: "warehouse",
									label: __("Receive Into"),
									options: "Warehouse",
									in_list_view: 1,
									columns: 2,
									get_query: () => ({ filters: { company: frm.doc.company, is_group: 0 } }),
								},
								{ fieldtype: "Data", fieldname: "remarks", label: __("Condition / Remarks"), in_list_view: 1, columns: 2 },
								{ fieldtype: "Data", fieldname: "ppe_assignment_item", hidden: 1 },
								{ fieldtype: "Data", fieldname: "issued_from", hidden: 1 },
							],
						},
					],
					primary_action_label: __("Receive Back"),
					primary_action(values) {
						const picked = (values.items || []).filter((r) => flt(r.qty) > 0);
						if (!picked.length) return frappe.msgprint(__("Enter a Return Qty on at least one item."));
						const over = picked.find((r) => flt(r.qty) > flt(r.with_employee));
						if (over) {
							return frappe.msgprint(
								__("{0}: the employee only has {1}.", [over.item_name, over.with_employee])
							);
						}
						const no_wh = picked.find((r) => !r.warehouse);
						if (no_wh) return frappe.msgprint(__("{0}: choose the warehouse to receive into.", [no_wh.item_name]));
						frappe
							.xcall(`${ASSIGNMENT_METHOD}.return_issued_ppe`, {
								name: frm.doc.name,
								reason: values.reason,
								rows: picked.map((r) => ({
									ppe_assignment_item: r.ppe_assignment_item,
									qty: r.qty,
									outcome: r.outcome,
									warehouse: r.warehouse,
									remarks: r.remarks,
									serial_nos: r.serial_nos || null,
								})),
							})
							.then(() => {
								d.hide();
								frappe.show_alert({ message: __("PPE received back"), indicator: "green" });
								frm.reload_doc();
							});
					},
				});
				d.show();
			});
	},

	// ── kit and holdings ───────────────────────────────────────────────────

	get_kit_items(frm, kit) {
		frappe
			.xcall("upande_ppe.ppe_management.doctype.ppe_kit.ppe_kit.get_kit_items", {
				employee: frm.doc.employee,
				company: frm.doc.company,
				kit: kit || null,
			})
			.then((r) => {
				if (!r.kit) {
					frappe.msgprint({
						title: __("No Kit Matches"),
						message: __("No enabled PPE Kit matches {0}. Add items by hand or set up a kit.", [
							frm.doc.employee_name || frm.doc.employee,
						]),
						indicator: "orange",
					});
					return;
				}
				frm.set_value("ppe_kit", r.kit);
				frm.clear_table("items");
				const missing = [];
				r.items.forEach((line) => {
					const row = frm.add_child("items", {
						warehouse: frm.doc.issue_warehouse,
						item_code: line.item_code,
						item_name: line.item_name,
						item_group: line.item_group,
						uom: line.uom,
						variant_of: line.variant_of,
						template_item: line.template_item,
						qty: line.qty,
						entitled_qty: line.entitled_qty,
						requirement: line.requirement,
						lifespan_years: line.lifespan_years,
						disposable: line.disposable || 0,
					});
					if (line.needs_size) missing.push(row.name);
				});
				frm.refresh_field("items");
				frm.events.size_button(frm);
				frappe.show_alert({
					message: __("Filled from kit {0}{1}", [r.kit, r.base_kit ? ` + ${r.base_kit}` : ""]),
					indicator: "green",
				});
				// Sizes not on record for the employee are picked straight away
				if (missing.length) upande_ppe.sizes.choose(frm, { table: "items", rows: missing, employee: frm.doc.employee });
			});
	},

	change_kit(frm, kit, on_cancel) {
		const d = new frappe.ui.Dialog({
			title: __("Change Kit"),
			fields: [
				{
					fieldtype: "HTML",
					options: `<p>${__("From {0} to {1}.", [
						`<b>${frappe.utils.escape_html(frm.__saved_kit || __("none"))}</b>`,
						`<b>${frappe.utils.escape_html(kit)}</b>`,
					])}</p><div class="text-muted small">${__(
						"The items are replaced with the new kit's items (sizes already picked are kept). The change shows in the activity below."
					)}</div>`,
				},
				{ fieldtype: "Small Text", fieldname: "reason", label: __("Reason (optional)") },
			],
			primary_action_label: __("Change Kit"),
			primary_action(v) {
				d.__done = true;
				frappe
					.xcall(`${ASSIGNMENT_METHOD}.change_kit`, { name: frm.doc.name, kit, reason: v.reason || null })
					.then(() => {
						d.hide();
						frappe.show_alert({ message: __("Kit changed to {0}", [kit]), indicator: "green" });
						frm.reload_doc();
					})
					.catch(() => (d.__done = false));
			},
		});
		d.onhide = () => !d.__done && on_cancel && on_cancel();
		d.show();
	},

	// One or more packs of a disposable kit, added as disposable lines (consumed on issue)
	add_disposable_kit(frm) {
		frappe
			.xcall("upande_ppe.ppe_management.doctype.ppe_kit.ppe_kit.get_disposable_kits", {
				employee: frm.doc.employee,
				company: frm.doc.company,
			})
			.then((kits) => {
				if (!kits.length) {
					frappe.msgprint(__("No disposable kit is set up for this employee. Create a PPE Kit with Disposable Kit ticked."), __("Disposable Kit"));
					return;
				}
				frappe.prompt(
					[
						{
							fieldtype: "Select",
							fieldname: "kit",
							label: __("Disposable Kit"),
							reqd: 1,
							options: kits.map((k) => ({ value: k.name, label: k.description ? `${k.name} · ${k.description}` : k.name })),
							default: kits[0].name,
						},
						{ fieldtype: "Float", fieldname: "packs", label: __("Number of Packs"), default: 1, reqd: 1 },
					],
					(v) =>
						frappe
							.xcall("upande_ppe.ppe_management.doctype.ppe_kit.ppe_kit.get_disposable_kit_lines", {
								kit: v.kit,
								packs: v.packs,
								employee: frm.doc.employee || null,
							})
							.then((lines) => {
								upande_ppe.drop_blank_rows(frm, "items", "item_code");
								const sizes = [];
								lines.forEach((l) => {
									const row = frm.add_child("items", {
										warehouse: frm.doc.issue_warehouse,
										item_code: l.item_code,
										item_name: l.item_name,
										item_group: l.item_group,
										uom: l.uom,
										variant_of: l.variant_of,
										template_item: l.template_item,
										qty: l.qty,
										lifespan_years: l.lifespan_years,
										disposable: 1,
									});
									if (l.needs_size) sizes.push(row.name);
								});
								frm.refresh_field("items");
								frm.dirty();
								frm.events.size_button(frm);
								frappe.show_alert({ message: __("{0} disposable lines added from {1}", [lines.length, v.kit]), indicator: "green" });
								if (sizes.length) upande_ppe.sizes.choose(frm, { table: "items", rows: sizes, employee: frm.doc.employee });
							}),
					__("Add Disposable Kit"),
					__("Add")
				);
			});
	},

	get_current_holdings(frm) {
		if (frm.doc.assignment_type !== "Replacement") frm.set_value("assignment_type", "Replacement");
		frappe
			.xcall("upande_ppe.ppe_management.utils.get_current_holdings", { employee: frm.doc.employee })
			.then((rows) => {
				const already = new Set((frm.doc.items || []).map((d) => d.replaces).filter(Boolean));
				rows = rows.filter((r) => !already.has(r.ppe_assignment_item));
				upande_ppe.pick_rows({
					title: __("Holdings to Replace"),
					rows,
					empty_message: __("{0} holds nothing that can be replaced.", [frm.doc.employee_name]),
					extra_fields: [
						{
							fieldtype: "Autocomplete",
							fieldname: "replacement_reason",
							label: __("Replacement Reason"),
							options: upande_ppe.reason_options(),
							reqd: 1,
							description: __("Applied to every ticked row; change it per row afterwards if needed."),
						},
					],
					columns: [
						{ fieldname: "item_name", label: "Item" },
						{ fieldname: "qty", label: "Qty" },
						{ fieldname: "issue_date", label: "Issued", format: (v) => frappe.datetime.str_to_user(v) },
						{ fieldname: "expiry_date", label: "Expires", format: (v) => (v ? frappe.datetime.str_to_user(v) : "—") },
						{ fieldname: "holding_status", label: "Status", format: (v) => upande_ppe.holding_pill(v) },
						{ fieldname: "ppe_assignment", label: "Assignment" },
					],
					primary_label: __("Add Replacement Lines"),
					action(picked, values) {
						const reason = upande_ppe.get_reason(values.replacement_reason) || {};
						upande_ppe.drop_blank_rows(frm, "items", "item_code");
						picked.forEach((h) => {
							frm.add_child("items", {
								warehouse: frm.doc.issue_warehouse,
								item_code: h.item_code,
								item_name: h.item_name,
								item_group: h.item_group,
								size: h.size,
								qty: h.qty,
								lifespan_years: h.lifespan_years,
								replacement_reason: values.replacement_reason,
								applicable_to_cost_recovery: reason.applicable_to_cost_recovery || 0,
								replaces: h.ppe_assignment_item,
								replaces_assignment: h.ppe_assignment,
							});
						});
						frm.refresh_field("items");
					},
				});
			});
	},

	// ── after issue ────────────────────────────────────────────────────────

	// Return of Old PPE: pick the items and where they go; a stock entry opens to check and submit
	receive_returned(frm) {
		frappe.xcall(`${ASSIGNMENT_METHOD}.get_replaceable_holdings`, { name: frm.doc.name }).then((rows) => {
			if (!rows.length) {
				frappe.msgprint(__("All the old items have been dealt with."), __("Return of Old PPE"));
				return;
			}
			const d = new frappe.ui.Dialog({
				title: __("Return of Old PPE"),
				fields: [
					{
						fieldtype: "Select",
						fieldname: "outcome",
						label: __("What happens to them"),
						reqd: 1,
						options: [
							{ value: "Send for Disposal", label: __("Send for Disposal") },
							{ value: "Return to Store", label: __("Return to Store (still usable)") },
							{ value: "Not Returned", label: __("Not Returned (lost or kept)") },
						],
						default: "Send for Disposal",
						change: () => d && d.set_df_property("remarks", "hidden", d.get_value("outcome") !== "Not Returned"),
					},
					{
						fieldtype: "MultiCheck",
						fieldname: "holdings",
						label: __("Old Items"),
						columns: 1,
						options: rows.map((r) => ({
							label: `${upande_ppe.item_label(r.item_code, r.item_name)} · ${__("Qty {0}", [flt(r.qty)])}${r.replacement_reason ? " · " + r.replacement_reason : ""}`,
							value: r.ppe_assignment_item,
							checked: 1,
						})),
					},
					{ fieldtype: "Small Text", fieldname: "remarks", label: __("Remarks"), hidden: 1 },
					{
						fieldtype: "HTML",
						options: `<div class="text-muted small">${__(
							"A draft stock entry opens with these items. Check it against what was actually handed in, then submit."
						)}</div>`,
					},
				],
				primary_action_label: __("Continue"),
				primary_action(v) {
					const holdings = d.get_field("holdings").get_checked_options();
					if (!holdings.length) return frappe.msgprint(__("Tick at least one old item."));
					frappe
						.xcall(`${ASSIGNMENT_METHOD}.make_old_ppe_return`, {
							name: frm.doc.name,
							outcome: v.outcome,
							holdings,
							remarks: v.remarks,
						})
						.then((se) => {
							d.hide();
							if (!se) {
								frappe.show_alert({ message: __("Recorded as not returned"), indicator: "orange" });
								return frm.reload_doc();
							}
							frappe.set_route("Form", "Stock Entry", se);
						});
				},
			});
			d.show();
		});
	},

	// The guided panel: what the acknowledgement is, where it stands and what can be done now
	// The employee's response: accepts the PPE, or raises concerns; signed either way
	acknowledge(frm) {
		const d = new frappe.ui.Dialog({
			title: __("Record Employee Response"),
			fields: [
				{
					fieldtype: "HTML",
					options: `<div class="text-muted small mb-2">${__(
						"Policy {0}. The employee confirms receipt of the items listed and agrees to wear them as trained (OSHA 2007 s.13), or raises concerns.",
						[frappe.utils.escape_html(frm.doc.policy || __("(none set)"))]
					)}</div>`,
				},
				{
					fieldtype: "Select",
					fieldname: "response",
					label: __("Response"),
					options: ["Accepts the PPE", "Raises Concerns"],
					default: "Accepts the PPE",
					reqd: 1,
				},
				{
					fieldtype: "Small Text",
					fieldname: "concerns",
					label: __("Concerns"),
					depends_on: "eval:doc.response=='Raises Concerns'",
					mandatory_depends_on: "eval:doc.response=='Raises Concerns'",
				},
				{ fieldtype: "Section Break" },
				{
					fieldtype: "Select",
					fieldname: "method",
					label: __("Signed"),
					options: ["Printed and Signed", "On-screen Signature"],
					default: "Printed and Signed",
					reqd: 1,
				},
				{
					fieldtype: "Attach",
					fieldname: "signed_copy",
					label: __("Scanned Signed Form"),
					depends_on: "eval:doc.method=='Printed and Signed'",
					mandatory_depends_on: "eval:doc.method=='Printed and Signed'",
				},
				{
					fieldtype: "Signature",
					fieldname: "signature",
					label: __("Employee Signature"),
					depends_on: "eval:doc.method=='On-screen Signature'",
					mandatory_depends_on: "eval:doc.method=='On-screen Signature'",
				},
			],
			primary_action_label: __("Record"),
			primary_action(v) {
				frappe
					.xcall(`${ASSIGNMENT_METHOD}.record_response`, Object.assign({ name: frm.doc.name }, v))
					.then(() => {
						d.hide();
						frappe.show_alert({
							message: v.response === "Raises Concerns" ? __("Concerns recorded") : __("Acknowledgement recorded"),
							indicator: v.response === "Raises Concerns" ? "orange" : "green",
						});
						frm.reload_doc();
					});
			},
		});
		d.show();
	},

	// "Choose Sizes" over the items, while a draft has lines that come in sizes
	size_button(frm) {
		upande_ppe.sizes.add_button(frm, "items", { employee: frm.doc.employee });
	},

	new_inspection(frm) {
		// A Standard Check covers everything the employee holds, not just this assignment
		frappe.new_doc("PPE Inspection", { inspection_type: "Standard Check", employee: frm.doc.employee });
	},
});

frappe.ui.form.on("PPE Assignment Item", {
	// Return By is needed only while some line is not disposable
	disposable(frm) {
		frm.layout.refresh_dependency();
	},
	items_remove(frm) {
		frm.layout.refresh_dependency();
		frm.events.size_button(frm);
	},

	items_add(frm, cdt, cdn) {
		if (frm.doc.issue_warehouse) frappe.model.set_value(cdt, cdn, "warehouse", frm.doc.issue_warehouse);
	},

	item_code(frm, cdt, cdn) {
		frm.events.refresh_available_qty(frm, cdt, cdn);
		if (frm.doc.docstatus === 0) {
			upande_ppe.sizes
				.on_item_change(frm, cdt, cdn, { employee: frm.doc.employee })
				?.then(() => frm.events.size_button(frm));
		}
	},

	warehouse(frm, cdt, cdn) {
		frm.events.refresh_available_qty(frm, cdt, cdn);
	},

	replacement_reason(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		const reason = upande_ppe.get_reason(row.replacement_reason);
		if (!reason) return;
		frappe.model.set_value(cdt, cdn, "applicable_to_cost_recovery", reason.applicable_to_cost_recovery);
		const notes = [];
		if (reason.requires_old_item_return) notes.push(__("the old item must be handed in"));
		if (reason.requires_attachment) notes.push(__("attach supporting evidence on this row"));
		if (reason.description) notes.push(reason.description);
		if (notes.length) frappe.show_alert({ message: `${__(row.replacement_reason)}: ${notes.join("; ")}`, indicator: "blue" }, 7);
	},

	applicable_to_cost_recovery(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		const reason = upande_ppe.get_reason(row.replacement_reason);
		if (row.applicable_to_cost_recovery && !(reason && reason.applicable_to_cost_recovery)) {
			frappe.model.set_value(cdt, cdn, "applicable_to_cost_recovery", 0);
			frappe.show_alert({ message: __("This reason is not applicable to cost recovery."), indicator: "orange" });
		}
	},

	before_items_remove(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (row.requirement === "Mandatory" && frm.doc.assignment_type === "Initial Issue") {
			frappe.throw(__("Mandatory kit items cannot be removed from an initial issue."));
		}
	},
});
