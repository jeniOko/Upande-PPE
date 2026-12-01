from frappe import _


def employee_dashboard(data):
	# PPE Cleaning, PPE Repair and PPE Disposal name the employee only on their
	# child rows, which the connections panel cannot count, so they are left out.
	data = data or {}
	data.setdefault("fieldname", "employee")
	data.setdefault("transactions", [])
	if not any(t.get("label") == _("PPE") for t in data["transactions"]):
		data["transactions"].append(
			{
				"label": _("PPE"),
				"items": ["PPE Assignment", "PPE Inspection", "PPE Exit Clearance"],
			}
		)
	return data
