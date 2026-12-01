"""Keep the PPE activity on an Employee Onboarding / Separation in step with this app.

HRMS turns each activity of the boarding into a Task. PPE Settings names the activity this app
owns (Onboarding Activity / Separation Activity: its name, or part of it; blank: none). Its task moves to
Working when the PPE work starts and to Completed when it is done; saving the Task lets HRMS
update the boarding's own progress and status.
"""

import frappe
from frappe import _
from frappe.utils import get_link_to_form

from upande_ppe.ppe_management.utils import get_settings

SETTING = {"Employee Onboarding": "onboarding_activity", "Employee Separation": "separation_activity"}
# Never move a task backwards from Completed, except to reopen it on a cancellation
ORDER = {"Open": 0, "Working": 1, "Pending Review": 2, "Completed": 3}


def find_activity(boarding_doctype, boarding_name):
	"""The boarding's PPE activity row, or None."""
	if not boarding_name or not frappe.db.exists(boarding_doctype, boarding_name):
		return None
	match = (get_settings().get(SETTING[boarding_doctype]) or "").strip().lower()
	if not match:
		return None  # not set up in PPE Settings: leave HR's activities alone
	boarding = frappe.get_doc(boarding_doctype, boarding_name)
	return next((a for a in boarding.activities if match in (a.activity_name or "").lower()), None)


def update_activity(boarding_doctype, boarding_name, status, source, note=None, reopen=False):
	"""Move the PPE activity's task to `status`; `source` is the PPE document doing it."""
	activity = find_activity(boarding_doctype, boarding_name)
	if not activity:
		return
	changed = False
	if activity.task and frappe.db.exists("Task", activity.task):
		task = frappe.get_doc("Task", activity.task)
		current = ORDER.get(task.status, 0)
		if task.status != status and (reopen or ORDER.get(status, 0) > current):
			task.status = status
			task.flags.ignore_permissions = True
			task.save()
			changed = True
	else:
		# No task (e.g. the activity has no user or role): note it once when done
		changed = status == "Completed" and not frappe.db.exists(
			"Comment",
			{"reference_doctype": boarding_doctype, "reference_name": boarding_name, "content": ["like", f"%{source.name}%"]},
		)
	if changed:
		text = note or _("PPE: {0} is {1}.").format(get_link_to_form(source.doctype, source.name), _(source.get("status") or status))
		frappe.get_doc(boarding_doctype, boarding_name).add_comment("Info", text)


def open_onboarding(employee):
	"""The employee's onboarding still in progress, if any."""
	if not employee:
		return None
	return frappe.db.get_value(
		"Employee Onboarding",
		{"employee": employee, "docstatus": ["<", 2], "boarding_status": ["!=", "Completed"]},
		"name",
		order_by="creation desc",
	)
