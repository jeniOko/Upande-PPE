from frappe import _


def get_data():
	return {
		"fieldname": "ppe_document",
		"non_standard_fieldnames": {"PPE Audit Log": "reference_name"},
		"transactions": [
			{"label": _("Request"), "items": ["Material Request", "Request for Quotation", "Supplier Quotation"]},
			{"label": _("Purchase"), "items": ["Purchase Order", "Purchase Receipt", "Purchase Invoice"]},
			{"label": _("Audit"), "items": ["PPE Audit Log"]},
		],
	}
