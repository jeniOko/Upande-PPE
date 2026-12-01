"""Daily job. Each step runs on its own so one failure never blocks the rest."""

import frappe
from frappe import _
from frappe.utils import add_days, get_link_to_form, getdate, nowdate

from upande_ppe.ppe_management.utils import get_settings, is_enabled, log_event, set_holding_status

# Holdings expiring within this many days are flagged Due for Replacement
REPLACEMENT_NOTICE_DAYS = 14


def daily():
	steps = [
		mark_expiring_holdings,
		create_expiry_replacements,
		remind_overdue_inspections,
		escalate_pending_acknowledgements,
	]
	if is_enabled("enable_ppe_cleaning"):
		steps += [
			"upande_ppe.ppe_management.doctype.ppe_cleaning_roster.ppe_cleaning_roster.create_roster_drafts",
			"upande_ppe.ppe_management.doctype.ppe_cleaning.ppe_cleaning.mark_overdue",
		]
	if is_enabled("enable_ppe_repair"):
		steps.append("upande_ppe.ppe_management.doctype.ppe_repair.ppe_repair.mark_overdue")

	for step in steps:
		fn = frappe.get_attr(step) if isinstance(step, str) else step
		try:
			fn()
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=_("PPE daily job failed: {0}").format(getattr(fn, "__name__", step)))


def mark_expiring_holdings():
	today = getdate(nowdate())
	rows = frappe.db.sql(
		"""select ai.name, ai.expiry_date, ai.holding_status from `tabPPE Assignment Item` ai
		join `tabPPE Assignment` a on a.name = ai.parent
		where a.docstatus = 1 and ai.expiry_date is not null
		and ai.holding_status in ('In Use', 'Due for Replacement') and ai.expiry_date <= %s""",
		add_days(today, REPLACEMENT_NOTICE_DAYS),
		as_dict=True,
	)
	for r in rows:
		if getdate(r.expiry_date) <= today:
			set_holding_status(r.name, "Expired", event=_("Expired"), remarks=_("Expiry date {0}").format(r.expiry_date))
		elif r.holding_status == "In Use":
			set_holding_status(
				r.name,
				"Due for Replacement",
				event=_("Due for replacement"),
				remarks=_("Expires on {0}").format(r.expiry_date),
			)


def create_expiry_replacements():
	"""One draft Replacement assignment per employee for expired holdings."""
	if not is_enabled("auto_create_expiry_replacements"):
		return
	reason = "End of Life"
	expired = frappe.db.sql(
		"""select ai.name, ai.item_code, ai.issued_qty, ai.lifespan_years, ai.template_item,
			a.employee, a.company
		from `tabPPE Assignment Item` ai join `tabPPE Assignment` a on a.name = ai.parent
		where a.docstatus = 1 and ai.holding_status = 'Expired'
		and not exists (
			select 1 from `tabPPE Assignment Item` r join `tabPPE Assignment` ra on ra.name = r.parent
			where r.replaces = ai.name and ra.docstatus < 2)""",
		as_dict=True,
	)
	by_employee = {}
	for r in expired:
		by_employee.setdefault((r.employee, r.company), []).append(r)

	for (employee, company), rows in by_employee.items():
		if frappe.db.get_value("Employee", employee, "status") != "Active":
			continue
		doc = frappe.new_doc("PPE Assignment")
		doc.employee = employee
		doc.company = company
		doc.assignment_type = "Replacement"
		doc.posting_date = nowdate()
		doc.source_doctype = "PPE Settings"
		doc.remarks = _("Drafted by the daily expiry job")
		for r in rows:
			doc.append(
				"items",
				{
					"item_code": r.item_code,
					"template_item": r.template_item,
					"qty": r.issued_qty,
					"lifespan_years": r.lifespan_years,
					"replacement_reason": reason,
					"replaces": r.name,
				},
			)
		doc.flags.ignore_permissions = True
		# Drafts for a person to finish; never block the action that raised them
		doc.flags.ignore_mandatory = True
		doc.insert()
		log_event(_("Expiry replacement drafted"), "Holding", reference=doc)


def remind_overdue_inspections():
	overdue = frappe.get_all(
		"PPE Inspection",
		filters={"docstatus": 0, "scheduled_date": ["<", nowdate()]},
		fields=["name", "employee_name", "item_name", "scheduled_date as due_date"],
		order_by="scheduled_date asc",
	)
	if not overdue:
		return
	recipients = users_with_permission("PPE Inspection", "submit")
	lines = "".join(
		f"<li>{get_link_to_form('PPE Inspection', o.name)}: {o.employee_name} – {o.item_name} (due {frappe.format(o.due_date, 'Date')})</li>"
		for o in overdue[:50]
	)
	notify(
		recipients,
		_("{0} PPE inspections are overdue").format(len(overdue)),
		f"<ul>{lines}</ul>" + (_("…and {0} more").format(len(overdue) - 50) if len(overdue) > 50 else ""),
		"PPE Inspection",
	)


def escalate_pending_acknowledgements():
	if get_settings().acknowledgement_timing != "After Issue":
		return
	pending = frappe.get_all(
		"PPE Assignment",
		filters={
			"docstatus": 1,
			"acknowledgement_status": "Pending",
			"acknowledgement_due_date": ["<", nowdate()],
		},
		fields=["name", "employee_name", "acknowledgement_due_date"],
		order_by="acknowledgement_due_date",
	)
	if not pending:
		return
	recipients = users_with_permission("PPE Assignment", "submit")
	lines = "".join(
		f"<li>{get_link_to_form('PPE Assignment', p.name)}: {p.employee_name} (due {frappe.format(p.acknowledgement_due_date, 'Date')})</li>"
		for p in pending[:50]
	)
	notify(
		recipients,
		_("{0} PPE acknowledgements are overdue").format(len(pending)),
		f"<ul>{lines}</ul>",
		"PPE Assignment",
	)


def users_with_permission(doctype, ptype="submit"):
	"""Who to tell about `doctype`: users whose roles have `ptype` on it (Role Permission Manager),
	leaving out System Managers unless nobody else has it."""
	from frappe.permissions import get_doctype_roles

	roles = set(get_doctype_roles(doctype, ptype))
	users = set()
	for exclude_admins in (True, False):
		wanted = roles - {"System Manager"} if exclude_admins else roles
		if not wanted:
			continue
		holders = frappe.get_all("Has Role", filters={"role": ["in", list(wanted)], "parenttype": "User"}, pluck="parent")
		users = set(
			frappe.get_all("User", filters={"name": ["in", holders or [""]], "enabled": 1, "user_type": "System User"}, pluck="name")
		) - {"Administrator"}
		if users:
			break
	return users


def notify(users, subject, message, document_type, document_name=None):
	"""Bell notification plus email, so escalations are visible and on record."""
	if not users:
		return
	from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

	enqueue_create_notification(
		list(users),
		{
			"type": "Alert",
			"subject": subject,
			"email_content": message,
			"document_type": document_type,
			"document_name": document_name,
			"from_user": "Administrator",
		},
	)


def submit_preapproved(doc, approver=None):
	"""Submit a PPE Assignment approved elsewhere (a submitted Bulk PPE Assignment).

	The approver of record is whoever approved the batch; the decision is still logged.
	"""
	doc.ppe_approver = approver or doc.ppe_approver or frappe.session.user
	doc.approval_status = "Approved"
	doc.flags.preapproved = True
	doc.flags.ignore_permissions = True
	doc.submit()
	return doc
