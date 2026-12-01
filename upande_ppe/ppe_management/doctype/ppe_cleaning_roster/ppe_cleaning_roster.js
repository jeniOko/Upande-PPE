// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

const ROSTER_METHOD = "upande_ppe.ppe_management.doctype.ppe_cleaning_roster.ppe_cleaning_roster";

frappe.ui.form.on("PPE Cleaning Roster", {
	setup(frm) {
		frm.set_query("cleaner", () => ({ filters: { status: "Active", company: frm.doc.company } }));
		frm.set_query("employee", "lines", () => ({ filters: { status: "Active", company: frm.doc.company } }));
		frm.set_query("department", "lines", () => ({ filters: { company: frm.doc.company } }));
		frm.set_query("item_code", "lines", upande_ppe.ppe_item_filter_query);
	},

	refresh(frm) {
		if (!upande_ppe.settings().enable_ppe_cleaning) {
			frm.set_intro(__("PPE Cleaning is switched off in PPE Settings."), "red");
		}
		if (frm.is_new()) return;

		frappe.xcall(`${ROSTER_METHOD}.preview`, { name: frm.doc.name }).then((r) => {
			frm.set_intro(
				__("Next collection {0}: {1} items from {2} employees currently match. The draft appears {3} day(s) before.", [
					r.next_collection_date ? frappe.datetime.str_to_user(r.next_collection_date) : "—",
					r.items,
					r.employees,
					cint(frm.doc.create_days_before),
				]),
				frm.doc.enabled ? "blue" : "orange"
			);
		});

		frm.add_custom_button(__("Run Now"), () =>
			frappe.confirm(__("Draft the next PPE Cleaning for this roster now?"), () =>
				frappe
					.xcall(`${ROSTER_METHOD}.run_now`, { name: frm.doc.name })
					.then((name) => frappe.set_route("Form", "PPE Cleaning", name))
			)
		);
		frm.add_custom_button(
			__("Cleanings"),
			() => frappe.set_route("List", "PPE Cleaning", { ppe_cleaning_roster: frm.doc.name }),
			__("View")
		);
	},
});
