"""The PPE app's logo: Upande's when upande_core is on this bench, else the PPE dust coat."""

from importlib.util import find_spec

UPANDE_LOGO = "/assets/upande_core/images/upande_logo.png"
PPE_LOGO = "/assets/upande_ppe/images/ppe.svg"


def app_logo():
	# An app on the bench has its images built and served, even on a site that does not install it
	return UPANDE_LOGO if find_spec("upande_core") else PPE_LOGO
