"""PPE approvers, handled the way HRMS handles leave and shift approvers.

An employee's PPE Approver comes from the Employee record, else from the PPE
Approver table on their department (or the nearest parent department that has
one). The approver gets the request shared with submit rights and a
notification; only they can set Approved or Rejected.
"""

import frappe
from frappe import _
from frappe.query_builder import Order
from frappe.utils import get_fullname, get_link_to_form

from upande_ppe.ppe_management.utils import get_settings

PARENTFIELD = "ppe_approvers"  # Department Approver rows on Department
DECISIONS = ("Approved", "Rejected")


def department_chain(department):
	"""The department and its ancestors, nearest first, skipping disabled ones."""
	if not department:
		return []
	bounds = frappe.db.get_value("Department", department, ["lft", "rgt"], as_dict=True)
	if not bounds:
		return []
	Department = frappe.qb.DocType("Department")
	return (
		frappe.qb.from_(Department)
		.select(Department.name)
		.where((Department.lft <= bounds.lft) & (Department.rgt >= bounds.rgt) & (Department.disabled == 0))
		.orderby(Department.lft, order=Order.desc)
	).run(pluck=True)


def department_approvers(departments, txt=""):
	if not departments:
		return []
	User = frappe.qb.DocType("User")
	Approver = frappe.qb.DocType("Department Approver")
	out = []
	for department in departments:
		out += (
			frappe.qb.from_(Approver)
			.join(User)
			.on(Approver.approver == User.name)
			.select(User.name, User.first_name, User.last_name)
			.where(
				(Approver.parent == department)
				& (Approver.parenttype == "Department")
				& (Approver.parentfield == PARENTFIELD)
				& (User.enabled == 1)
				& (User.name.like(f"%{txt}%"))
			)
			.orderby(Approver.idx)
		).run(as_list=True)
	return out


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_ppe_approvers(doctype: str, txt: str, searchfield: str, start: int, page_len: int, filters: dict):
	"""Link query for the PPE Approver field, like HRMS get_approvers."""
	if not filters.get("employee"):
		frappe.throw(_("Please select Employee first."))
	employee = frappe.db.get_value("Employee", filters["employee"], ["employee_name", "department", "ppe_approver"], as_dict=True)
	approvers = []
	if employee.ppe_approver:
		user = frappe.db.get_value("User", {"name": employee.ppe_approver, "enabled": 1}, ["name", "first_name", "last_name"])
		if user:
			approvers.append(user)
	departments = department_chain(filters.get("department") or employee.department)
	approvers += department_approvers(departments, txt)

	if not approvers:
		if not frappe.utils.cint(get_settings().ppe_approver_mandatory):
			return []  # optional (PPE Settings): the request is submitted without one
		msg = _("Please set {0} for the Employee: {1}").format(
			frappe.bold(_("PPE Approver")), get_link_to_form("Employee", filters["employee"], employee.employee_name)
		)
		if departments:
			msg += " " + _("or for the Employee's Department: {0}").format(
				get_link_to_form("Department", employee.department)
			)
		frappe.throw(msg, title=_("PPE Approver Missing"))
	return list(dict.fromkeys(tuple(a) for a in approvers))


@frappe.whitelist()
def get_default_ppe_approver(employee):
	"""The employee's own PPE Approver, else the first one on the nearest department."""
	frappe.has_permission("PPE Assignment", "read", throw=True)
	emp = frappe.db.get_value("Employee", employee, ["department", "ppe_approver"], as_dict=True)
	if not emp:
		return None
	if emp.ppe_approver and frappe.db.get_value("User", emp.ppe_approver, "enabled"):
		return emp.ppe_approver
	first = department_approvers(department_chain(emp.department))
	return first[0][0] if first else None


def share_with_approver(doc):
	"""Give the approver submit rights on this one request; withdraw them when the approver changes."""
	if doc.ppe_approver and not frappe.has_permission(doc=doc, ptype="submit", user=doc.ppe_approver):
		frappe.share.add_docshare(
			doc.doctype, doc.name, doc.ppe_approver, submit=1, flags={"ignore_share_permission": True}
		)
	before = doc.get_doc_before_save()
	if before and before.ppe_approver and before.ppe_approver != doc.ppe_approver:
		frappe.share.remove(doc.doctype, doc.name, before.ppe_approver, flags={"ignore_share_permission": True})


def notify(users, subject, doc, message="", include_self=False):
	from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

	users = [u for u in users if u and (include_self or u != frappe.session.user)]
	if users:
		enqueue_create_notification(
			users,
			{
				"type": "Alert",
				"subject": subject,
				"email_content": message,
				"document_type": doc.doctype,
				"document_name": doc.name,
				# Frappe drops notifications to oneself; a reminder the system raises comes from it
				"from_user": "Administrator" if include_self else frappe.session.user,
			},
		)


def notify_approver(doc):
	email_approver(doc)
	notify(
		[doc.ppe_approver],
		_("PPE request for {0} is waiting for your approval").format(doc.employee_name),
		doc,
		_("{0} raised {1} ({2}). Open it to approve or reject.").format(
			get_fullname(doc.owner), get_link_to_form(doc.doctype, doc.name), _(doc.assignment_type)
		),
	)


def notify_decision(doc):
	email_decision(doc)
	requester = doc.owner
	employee_user = frappe.db.get_value("Employee", doc.employee, "user_id")
	notify(
		[requester, employee_user],
		_("PPE request for {0} was {1}").format(doc.employee_name, _(doc.approval_status).lower()),
		doc,
		doc.approver_remarks or "",
	)


def notify_draft_requests(assignments, request_names):
	"""PPE Settings said Create as Draft: tell each PPE Approver there is a request to review."""
	drafts = [n for n in request_names if n and frappe.db.get_value("Material Request", n, "docstatus") == 0]
	if not drafts:
		return
	approvers = {a.ppe_approver for a in assignments if a.ppe_approver}
	for name in drafts:
		mr = frappe.get_doc("Material Request", name)
		for user in approvers:
			if not frappe.has_permission(doc=mr, ptype="read", user=user):
				frappe.share.add_docshare(mr.doctype, mr.name, user, read=1, flags={"ignore_share_permission": True})
		kind = _("Purchase Material Request") if mr.material_request_type == "Purchase" else _("Material Request")
		notify(
			approvers,
			_("{0} {1} is a draft waiting for your review").format(kind, mr.name),
			mr,
			_("Raised for {0}. Review it and submit it from the PPE Assignment (Submit Material Request).").format(
				", ".join(get_link_to_form("PPE Assignment", a.name) for a in assignments[:10])
			),
			include_self=True,  # the approver who just approved still has this to do
		)


# ── Follow via Email (as on HRMS Leave Application) ──────────────────────────

APPROVAL_TEMPLATE = "PPE Approval Notification"
STATUS_TEMPLATE = "PPE Status Notification"
APPROVER_CHANGE_TEMPLATE = "PPE Approver Change Notification"


def render_template(setting, fallback, doc, extra=None):
	name = get_settings().get(setting) or fallback
	if not frappe.db.exists("Email Template", name):
		return None, None
	template = frappe.get_doc("Email Template", name)
	args = doc.as_dict()
	args.update(link=frappe.utils.get_url_to_form(doc.doctype, doc.name), requester_name=get_fullname(doc.owner))
	args.update(extra or {})
	return frappe.render_template(template.subject, args), frappe.render_template(template.response_, args)


def send_email(doc, recipients, setting, fallback, extra=None):
	"""Email as a Communication on the assignment, so it shows on its timeline (the audit trail)."""
	from frappe.core.doctype.communication.email import _make
	from frappe.email.doctype.email_account.email_account import EmailAccount

	if not frappe.utils.cint(doc.get("follow_via_email")):
		return
	recipients = sorted({r for r in recipients if r and r != "Administrator"})
	if not recipients:
		return
	subject, message = render_template(setting, fallback, doc, extra)
	if not subject:
		return
	if not EmailAccount.find_outgoing(match_by_doctype=doc.doctype, _raise_error=False):
		frappe.msgprint(
			_("Follow via Email: no outgoing email account is set up, so no email was sent."),
			alert=True,
			indicator="orange",
		)
		return
	_make(
		doctype=doc.doctype,
		name=doc.name,
		subject=subject,
		content=message,
		recipients=recipients,
		send_email=True,
		email_template=get_settings().get(setting) or fallback,
		raw_html=True,
	)


def email_approver(doc):
	approver_email = frappe.db.get_value("User", doc.ppe_approver, "email") if doc.ppe_approver else None
	send_email(doc, [approver_email], "ppe_approval_notification_template", APPROVAL_TEMPLATE)


def notify_approver_change(doc, previous):
	"""The request moved to another approver: the new one is asked (notify_approver), the
	previous one is told it is off their list."""
	if not previous or previous == doc.ppe_approver:
		return
	notify_approver(doc)
	previous_name = get_fullname(previous)
	send_email(
		doc,
		[frappe.db.get_value("User", previous, "email")],
		"ppe_approver_change_notification_template",
		APPROVER_CHANGE_TEMPLATE,
		{"previous_approver_name": previous_name},
	)
	notify(
		[previous],
		_("PPE request for {0} has moved to {1}").format(doc.employee_name, doc.ppe_approver_name or doc.ppe_approver),
		doc,
		_("No action is needed from you on {0} any more.").format(get_link_to_form(doc.doctype, doc.name)),
	)
	doc.add_comment(
		"Info",
		_("PPE Approver changed from {0} to {1}").format(previous_name, doc.ppe_approver_name or doc.ppe_approver),
	)


def email_decision(doc):
	employee_email = frappe.db.get_value("Employee", doc.employee, ["prefered_email", "user_id"], as_dict=True) or {}
	requester = frappe.db.get_value("User", doc.owner, "email") if doc.owner != "Administrator" else None
	send_email(
		doc,
		[employee_email.get("prefered_email") or employee_email.get("user_id"), requester],
		"ppe_status_notification_template",
		STATUS_TEMPLATE,
	)
