from frappe import _


def get_data():
	return {
		"fieldname": "ppe_document",
		"non_standard_fieldnames": {"PPE Assignment": "source_name", "PPE Audit Log": "reference_name"},
		"transactions": [
			{"label": _("Stock"), "items": ["Material Request", "Stock Entry"]},
			{"label": _("Temporary Cover"), "items": ["PPE Assignment"]},
			{"label": _("Audit"), "items": ["PPE Audit Log"]},
		],
	}
