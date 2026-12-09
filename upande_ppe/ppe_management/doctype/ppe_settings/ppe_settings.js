// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.ui.form.on("PPE Settings", {
	setup(frm) {
		const by_company = (extra) => (doc, cdt, cdn) => ({
			filters: Object.assign({ company: locals[cdt][cdn].company, is_group: 0 }, extra || {}),
		});
		frm.set_query("issue_warehouse", "company_defaults", by_company());
		frm.set_query("disposal_warehouse", "company_defaults", by_company());
		frm.set_query("default_cost_center", "company_defaults", by_company());
		frm.set_query("ppe_policy", "company_defaults", () => ({ filters: { disabled: 0, hr: 1 } }));
		frm.set_query("repair_service_item", () => ({ filters: { is_stock_item: 0, is_purchase_item: 1, disabled: 0 } }));
		frm.set_query("ppe_expense_account", "company_defaults", by_company({ root_type: "Expense" }));
		frm.set_query("employee_recovery_receivable_account", "company_defaults", by_company({ account_type: "Receivable" }));
		frm.set_query("ppe_recovery_account", "company_defaults", by_company());
		frm.set_query("ppe_deduction_salary_component", () => ({ filters: { type: "Deduction" } }));
	},

	refresh(frm) {
		frm.add_custom_button(__("Setup Guide"), () => frm.events.start_guide(frm));
		frm.add_custom_button(__("Open PPE Workspace"), () => frappe.set_route("ppe"));
		// The guide opens by itself the first time, while the essentials are still missing
		const key = `ppe_settings_guide_seen:${frappe.session.user}`;
		let seen = false;
		try {
			seen = !!localStorage.getItem(key);
		} catch (e) {
			seen = true;
		}
		if (!seen && !frm.events.essentials_done(frm)) {
			try {
				localStorage.setItem(key, "1");
			} catch (e) {
				/* private window: the guide just shows again next time */
			}
			setTimeout(() => frm.events.start_guide(frm), 600);
		}
	},

	essentials_done(frm) {
		const doc = frm.doc;
		return (
			(doc.ppe_item_groups || []).length > 0 &&
			(doc.company_defaults || []).some((d) => d.disposal_warehouse && d.ppe_expense_account)
		);
	},

	start_guide(frm) {
		// While the guide is open the page is locked: only its Next / Previous / Close respond,
		// so nobody wanders to another tab or field mid-guide. The guide itself moves the page.
		const unlock = frm.events.lock_page(frm);
		let watcher;
		const end = () => {
			document.body.classList.remove("ppe-setup-guide");
			unlock();
			clearInterval(watcher);
			$(document).off("click.ppe_guide");
		};
		// Frappe's tours cannot be closed by default; Close ends this guide (and unlocks the page)
		$(document).on("click.ppe_guide", "#driver-popover-item .driver-close-btn", () => {
			frm.tour.driver?.reset(true);
			end();
		});
		document.body.classList.add("ppe-setup-guide"); // the guide's look (ppe.bundle.css)
		frappe.router.on("change", end);
		frm.tour.init({ on_finish: end }).then(() => {
			// The tour restarts at a step when it moves to another tab, without scrolling the form:
			// bring that step's field into view first, or its pop-up opens off screen
			if (!frm.tour.__ppe_scroll) {
				const start = frm.tour.start.bind(frm.tour);
				frm.tour.start = (idx) => {
					const step = (frappe.tour["PPE Settings"] || [])[idx || 0];
					// the wrapper is a jQuery list for some fields and a plain element for others
					$(frm.get_field(step?.fieldname)?.wrapper).get(0)?.scrollIntoView({ block: "center" });
					start(idx);
				};
				frm.tour.__ppe_scroll = true;
			}
			frm.tour.start();
			// Close (or Done, or leaving the page) removes the pop-up: unlock then
			watcher = setInterval(() => {
				if (!document.querySelector("#driver-popover-item")) end();
			}, 400);
		});
	},

	lock_page() {
		const in_guide = (e) => e.target?.closest?.("#driver-popover-item");
		const block = (e) => {
			if (in_guide(e)) return;
			e.preventDefault();
			e.stopPropagation();
		};
		// Left / Right still move between steps (Frappe's tour keys); scrolling keys do not scroll
		const scroll_keys = [" ", "PageUp", "PageDown", "Home", "End", "ArrowUp", "ArrowDown", "Tab"];
		const keys = (e) => {
			if (scroll_keys.includes(e.key) && !in_guide(e)) block(e);
		};
		const events = [
			["wheel", block],
			["touchmove", block],
			["pointerdown", block],
			["mousedown", block],
			["click", block],
			["keydown", keys],
		];
		const opts = { capture: true, passive: false };
		events.forEach(([type, fn]) => document.addEventListener(type, fn, opts));
		return () => events.forEach(([type, fn]) => document.removeEventListener(type, fn, opts));
	},

	enable_ppe_charges(frm) {
		if (frm.doc.enable_ppe_charges) {
			frappe.msgprint({
				title: __("Before Switching On Charges"),
				message: __(
					"OSHA 2007 s.6 bars deductions for PPE provided under the Act. Charges here apply only to loss or damage through the employee's own fault, after show-cause and signed consent (Employment Act s.19). Confirm the client's position with their HR or legal advisor."
				),
				indicator: "orange",
			});
		}
	},
});

frappe.ui.form.on("PPE Company Default", {
	company(frm, cdt, cdn) {
		["issue_warehouse", "disposal_warehouse", "default_cost_center", "ppe_expense_account",
			"employee_recovery_receivable_account", "ppe_recovery_account"].forEach((f) =>
			frappe.model.set_value(cdt, cdn, f, null)
		);
	},
});

// Setup Guide: Frappe's form tour, step by step through what a site needs before PPE goes live
frappe.tour["PPE Settings"] = [
	{
		fieldname: "ppe_item_groups",
		title: __("1. PPE Item Groups (required)"),
		description: __("Pick the item groups that hold PPE. Their items, and items in groups under them, can go on kits and assignments."),
		position: "bottom",
	},
	{
		fieldname: "company_defaults",
		title: __("2. Company Defaults (required)"),
		description: __("One row per company: the issue and disposal warehouses, the PPE expense account and cost center, and the PPE policy employees acknowledge."),
		position: "bottom",
	},
	{
		fieldname: "ppe_approver_mandatory",
		title: __("3. Approvers"),
		description: __("Set the PPE Approver on the Employee, or in the PPE Approver table on their Department. Tick this to make an approver required."),
		position: "right",
	},
	{
		fieldname: "material_request_action",
		title: __("4. Store Requests"),
		description: __("What happens to the store's Material Request when a request is approved: created and submitted, left as a draft, or not created."),
		position: "left",
	},
	{
		fieldname: "replacement_reasons",
		title: __("5. Replacement Reasons"),
		description: __("The reasons used on replacements. Defaults are provided: adjust which ones expect the old item back or may be charged."),
		position: "bottom",
	},
	{
		fieldname: "acknowledgement_timing",
		title: __("6. Acknowledgement"),
		description: __("Whether employees acknowledge their PPE before the store issues it, or within a few days after."),
		position: "bottom",
	},
	{
		fieldname: "auto_create_inspection_schedule",
		title: __("7. Inspections"),
		description: __("Tick to plan inspections automatically when PPE is issued, at a share of each item's lifespan."),
		position: "bottom",
	},
	{
		fieldname: "enable_ppe_cleaning",
		title: __("8. Cleaning, Repair & Disposal"),
		description: __("Switch on cleaning and repair when the site is ready for them, and set the service items procurement buys."),
		position: "right",
	},
	{
		fieldname: "enable_ppe_charges",
		title: __("9. Cost Recovery"),
		description: __("Leave off unless HR or legal has approved charging employees for PPE lost or damaged through their own fault."),
		position: "right",
	},
	{
		fieldname: "auto_create_exit_clearance",
		title: __("10. Exit Clearance"),
		description: __("Tick to draft an exit clearance when an employee is separated, so their PPE is collected."),
		position: "right",
	},
].map((step, i) => Object.assign(step, { idx: i + 1 })); // the tour moves between tabs by step number
