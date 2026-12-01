from frappe import _


def get_data():
	return {
		"fieldname": "ppe_assignment",
		"non_standard_fieldnames": {"Additional Salary": "ref_docname"},
		"internal_links": {"Material Request": "material_request"},
		"transactions": [
			# Entries that move this assignment's PPE: issue, returns, disposal collection
			{"label": _("Stock"), "items": ["Material Request", "Stock Entry"]},
			{"label": _("Inspection"), "items": ["PPE Inspection"]},
			{"label": _("Recovery"), "items": ["Additional Salary"]},
			{"label": _("Audit"), "items": ["PPE Audit Log"]},
		],
	}
