"""PPE serial numbers: free text on PPE lines, so stock and Purchase Receipts stay unserialized.

Serials are always optional. When recorded, each physical unit gets a PPE Serial No record with
its own status and history:
- made from the PPE Issue lines (or the opening entry) of a holding, whose line keeps the list;
- moved with its holding (set_holding_status calls follow()); when a document handles only some
  of a holding's units, its line names them (Serial Nos), and only those move;
- a number is held by one person at a time for the same item; a unit returned to the store
  continues its record when it is issued again.
"""

import re
from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils import flt, get_link_to_form, now_datetime

from upande_ppe.ppe_management.utils import ACTIVE_HOLDING_STATUSES, CLOSED_HOLDING_STATUSES

UNIT = "PPE Serial No"
# Still with the employee: in use, or replaced and waiting to be collected
HELD_STATUSES = (*ACTIVE_HOLDING_STATUSES, "Replaced")
# Off the holding for good: in the store, or gone
FINAL_STATUSES = ("Returned to Stock", "Disposed", "Lost", "Written Off", "Consumed")


def parse(text):
	"""Serials typed one per line (commas also accepted), trimmed, blanks dropped, order kept."""
	return [s.strip() for s in re.split(r"[\n,]", text or "") if s.strip()]


def join(serials):
	return "\n".join(serials)


def clean_line(row, field, qty, label):
	"""Tidy the line's serials to one per line; no repeats, no more than its qty. Returns them."""
	serials = parse(row.get(field))
	seen, repeated = set(), []
	for s in serials:
		key = s.casefold()
		if key in seen:
			repeated.append(s)
		seen.add(key)
	if repeated:
		frappe.throw(_("{0}: serial no {1} is entered twice.").format(label, frappe.bold(repeated[0])), title=_("Duplicate Serial No"))
	if len(serials) > flt(qty):
		frappe.throw(
			_("{0}: {1} serial nos entered for a quantity of {2}.").format(label, len(serials), frappe.format(qty)),
			title=_("Too Many Serial Nos"),
		)
	setattr(row, field, join(serials) or None)
	return serials


def check_unique(lines):
	"""`lines` are (item_code, serials, label, own_parent). A serial may appear once per item across
	these lines, and must not be held by anyone else already."""
	seen = {}
	for item_code, serials, label, _own in lines:
		for s in serials:
			key = (item_code, s.casefold())
			if key in seen:
				frappe.throw(
					_("{0}: serial no {1} of {2} is also on {3}.").format(label, frappe.bold(s), item_code, seen[key]),
					title=_("Duplicate Serial No"),
				)
			seen[key] = label
	for item_code, serials, label, own_parent in lines:
		for s in serials:
			holder = find_holder(item_code, s, exclude_parent=own_parent)
			if holder:
				frappe.throw(
					_("{0}: serial no {1} of {2} is already held by {3} on {4}.").format(
						label,
						frappe.bold(s),
						item_code,
						frappe.bold(holder.holder or holder.employee),
						frappe.utils.get_link_to_form("PPE Assignment", holder.parent),
					),
					title=_("Serial No Already Held"),
				)


def find_holder(item_code, serial, exclude_parent=None):
	"""The unit of this item with this number that someone still holds, if any."""
	filters = {"item_code": item_code, "serial_no": serial, "status": ["in", HELD_STATUSES]}
	if exclude_parent:
		filters["ppe_assignment"] = ["!=", exclude_parent]
	for u in frappe.get_all(UNIT, filters=filters, fields=["ppe_assignment as parent", "employee", "employee_name as holder", "serial_no"]):
		if u.serial_no.casefold() == serial.casefold():
			return u


def validate_issue_serials(se):
	"""PPE Issue lines: the numbers on the units handed over."""
	lines = []
	for d in se.items:
		if not d.get("ppe_assignment_item"):
			continue
		label = _("Row {0}").format(d.idx)
		serials = clean_line(d, "ppe_serial_nos", d.transfer_qty or d.qty, label)
		if serials:
			lines.append((d.item_code, serials, label, None))
	check_unique(lines)


def validate_opening_serials(doc):
	"""Opening PPE Assignment lines: the numbers on the units the employee already has."""
	lines = []
	for d in doc.items:
		label = _("Row {0}").format(d.idx)
		serials = clean_line(d, "serial_nos", d.qty, label)
		if serials:
			lines.append((d.item_code, serials, label, doc.name))
	check_unique(lines)


def validate_bulk_opening_serials(bulk):
	"""Bulk opening rows: checked before any assignment is made, so a clash shows on the bulk."""
	lines = []
	for d in bulk.items:
		label = _("Row {0} ({1})").format(d.idx, d.employee_name or d.employee)
		serials = clean_line(d, "serial_nos", d.qty, label)
		if serials:
			lines.append((d.item_code, serials, label, d.get("created_assignment")))
	check_unique(lines)


def issued_serials(row_name):
	"""The serials of a holding's submitted PPE Issue entries, in issue order."""
	rows = frappe.db.sql(
		"""select sed.ppe_serial_nos from `tabStock Entry Detail` sed
		join `tabStock Entry` se on se.name = sed.parent
		where sed.ppe_assignment_item = %s and se.docstatus = 1 and se.stock_entry_type = 'PPE Issue'
		order by se.posting_date, se.posting_time, se.creation, sed.idx""",
		row_name,
	)
	return join([s for (text,) in rows for s in parse(text)]) or None


# ── unit records ─────────────────────────────────────────────────────────────


def units_of(holding, statuses=None):
	filters = {"ppe_assignment_item": holding}
	if statuses:
		filters["status"] = ["in", statuses]
	return frappe.get_all(UNIT, filters=filters, fields=["name", "serial_no", "status"], order_by="creation")


def available_units(holding):
	"""The units still on the holding line (with the employee, or collected for disposal)."""
	return [u for u in units_of(holding) if u.status not in FINAL_STATUSES]


def add_event(unit, event, reference=None, from_status=None, to_status=None, remarks=None):
	unit.append(
		"history",
		{
			"timestamp": now_datetime(),
			"event": event,
			"from_status": from_status,
			"to_status": to_status,
			"reference_doctype": reference.doctype if reference else None,
			"reference_name": reference.name if reference else None,
			"employee": unit.employee,
			"remarks": remarks,
		},
	)


def save_unit(unit):
	unit.flags.ignore_permissions = True
	unit.save()


def set_holder(unit, holding):
	unit.update(
		{
			"employee": holding.employee,
			"employee_name": holding.employee_name,
			"ppe_assignment": holding.parent,
			"ppe_assignment_item": holding.name,
			"company": holding.company,
			"issue_date": holding.issue_date,
			"expiry_date": holding.expiry_date,
		}
	)


def get_holding_info(holding_name):
	return frappe.db.sql(
		"""select ai.name, ai.parent, ai.item_code, ai.serial_nos, ai.holding_status, ai.issue_date, ai.expiry_date,
			ai.stock_entry, a.employee, a.employee_name, a.company, a.is_opening
		from `tabPPE Assignment Item` ai join `tabPPE Assignment` a on a.name = ai.parent
		where ai.name = %s""",
		holding_name,
		as_dict=True,
	)[0]


def sync_units(holding_name, reference=None):
	"""Make the holding's unit records match its line's serial list: a unit for each new number
	(continuing the record of one back in the store), and the units of numbers no longer on it
	(an issue or opening entry cancelled) taken off it."""
	h = get_holding_info(holding_name)
	wanted = parse(h.serial_nos)
	existing = {u.serial_no.casefold(): u for u in units_of(h.name)}
	for serial in wanted:
		if serial.casefold() in existing:
			continue
		in_store = [
			u
			for u in frappe.get_all(
				UNIT,
				filters={"item_code": h.item_code, "serial_no": serial, "status": "Returned to Stock"},
				fields=["name", "serial_no"],
			)
			if u.serial_no.casefold() == serial.casefold()
		]
		unit = frappe.get_doc(UNIT, in_store[0].name) if in_store else frappe.new_doc(UNIT)
		before = None if unit.is_new() else unit.status
		unit.update({"serial_no": serial, "item_code": h.item_code, "status": h.holding_status or "In Use"})
		set_holder(unit, h)
		unit.issued_by_doctype = reference.doctype if reference else "PPE Assignment"
		unit.issued_by = reference.name if reference else h.parent
		event = _("Opening balance") if h.is_opening == "Yes" else _("Issued")
		add_event(unit, event, reference, before, unit.status, _("To {0}").format(h.employee_name or h.employee or "-"))
		if unit.is_new():
			unit.flags.ignore_permissions = True
			unit.insert()
		else:
			save_unit(unit)
	wanted_keys = {s.casefold() for s in wanted}
	for key, u in existing.items():
		if key not in wanted_keys:
			take_off_holding(u.name, reference)


def take_off_holding(unit_name, reference=None):
	"""The issue or opening entry that put this unit on a holding was cancelled: a unit that
	came from the store goes back there; one first recorded by it is deleted."""
	unit = frappe.get_doc(UNIT, unit_name)
	earlier = [e for e in unit.history if e.reference_name and e.reference_name != unit.issued_by]
	if not earlier:
		frappe.delete_doc(UNIT, unit.name, ignore_permissions=True, force=True)
		return
	before = unit.status
	unit.status = "Returned to Stock"
	unit.update({"employee": None, "employee_name": None, "ppe_assignment": None, "ppe_assignment_item": None})
	add_event(unit, _("Issue cancelled"), reference, before, unit.status, _("Back in the store"))
	save_unit(unit)


def remove_units(holding_name, reference=None):
	for u in units_of(holding_name):
		take_off_holding(u.name, reference)


def move_unit(unit_name, status, reference=None, event=None, remarks=None):
	unit = frappe.get_doc(UNIT, unit_name)
	before = unit.status
	if before == status:
		return
	unit.status = status
	if status == "Returned to Stock":
		# Back in the store: no one holds it (the history keeps who did; the holding link stays,
		# so cancelling the return brings it back)
		unit.update({"employee": None, "employee_name": None})
	elif status not in FINAL_STATUSES and unit.ppe_assignment_item:
		set_holder(unit, get_holding_info(unit.ppe_assignment_item))
	add_event(unit, event or _("Now {0}").format(_(status)), reference, before, status, remarks)
	save_unit(unit)


# Which units a document names for each holding, when it is not read from its own lines
_picks = {}


@contextmanager
def picking(mapping):
	"""`mapping` is {holding: [serials]} for status changes made inside the block."""
	key = id(mapping)
	_picks[key] = mapping
	try:
		yield
	finally:
		_picks.pop(key, None)


def picks_for(holding_name, reference=None):
	"""The serials a document names for a holding, or None when it names none."""
	for mapping in _picks.values():
		if mapping.get(holding_name):
			return parse(join(mapping[holding_name]) if isinstance(mapping[holding_name], list) else mapping[holding_name])
	if not reference or reference.doctype == "PPE Assignment" or not hasattr(reference, "meta"):
		return None
	if reference.doctype == "Stock Entry" and reference.get("stock_entry_type") == "PPE Issue":
		return None  # an issue's numbers are new units, made by sync_units
	out = []
	for df in reference.meta.get_table_fields():
		for row in reference.get(df.fieldname) or []:
			if row.get("ppe_assignment_item") == holding_name:
				out += parse(row.get("serial_nos") or row.get("ppe_serial_nos"))
	return out or None


def follow(holding_name, previous, status, reference=None, event=None, remarks=None):
	"""Called when a holding changes status: its units move with it, or only those the document names."""
	if not status or not frappe.db.exists(UNIT, {"ppe_assignment_item": holding_name}):
		return  # no numbers recorded, or the issue itself was reversed (sync_units handles that)
	if previous in CLOSED_HOLDING_STATUSES:
		# Reversal (a return, disposal or write-off cancelled): the units it had moved come back
		candidates = units_of(holding_name, [previous])
	else:
		candidates = [u for u in units_of(holding_name) if u.status not in CLOSED_HOLDING_STATUSES]
	picked = picks_for(holding_name, reference)
	if picked:
		keys = {p.casefold() for p in picked}
		candidates = [u for u in candidates if u.serial_no.casefold() in keys]
	for u in candidates:
		move_unit(u.name, status, reference, event, remarks)


def move_returned_part(holding_name, status, reference, serials, event=None, remarks=None):
	"""Part of a holding came back (the holding stays open): only the units named move."""
	keys = {s.casefold() for s in serials or []}
	for u in available_units(holding_name):
		if u.serial_no.casefold() in keys:
			move_unit(u.name, status, reference, event, remarks)


def undo_returned_part(holding_name, reference):
	"""A part return was cancelled: the units it moved are back with the employee."""
	for u in units_of(holding_name, ["Returned", "Returned to Stock"]):
		unit = frappe.get_doc(UNIT, u.name)
		last = unit.history[-1] if unit.history else None
		if last and last.reference_doctype == reference.doctype and last.reference_name == reference.name:
			unit.status = last.from_status or "In Use"
			set_holder(unit, get_holding_info(holding_name))
			add_event(unit, _("Return reversed"), reference, u.status, unit.status)
			save_unit(unit)


# ── naming units on PPE documents ────────────────────────────────────────────


def validate_unit_picks(doc, method=None):
	"""PPE lines that name the units they handle (Serial Nos): each must be one of the holding's
	units. A line covering all of them is filled in; one covering only some must name them, when
	every unit on the holding has a number."""
	field = "ppe_serial_nos" if doc.doctype == "Stock Entry" else "serial_nos"
	if doc.doctype == "Stock Entry":
		from upande_ppe.ppe_management.stock import RETURN_OUTCOME_BY_TYPE

		if doc.get("stock_entry_type") not in RETURN_OUTCOME_BY_TYPE:
			return
	for df in doc.meta.get_table_fields():
		for row in doc.get(df.fieldname) or []:
			holding = row.get("ppe_assignment_item")
			if not holding or not frappe.get_meta(row.doctype).has_field(field):
				continue
			units = available_units(holding)
			if not units:
				continue
			label = _("Row {0} ({1})").format(row.idx, row.get("item_name") or row.get("item_code"))
			qty = flt(row.get("transfer_qty") or row.get("qty")) or 1
			picked = clean_line(row, field, qty, label)
			names = {u.serial_no.casefold(): u.serial_no for u in units}
			for s in picked:
				if s.casefold() not in names:
					frappe.throw(
						_("{0}: serial no {1} is not on this holding. Its units: {2}.").format(
							label, frappe.bold(s), ", ".join(names.values())
						),
						title=_("Unknown Serial No"),
					)
			if picked:
				continue
			if qty >= len(units):
				setattr(row, field, join([u.serial_no for u in units][: int(qty)]))
				continue
			h = frappe.db.get_value("PPE Assignment Item", holding, ["issued_qty", "returned_qty"], as_dict=True)
			if len(units) >= flt(h.issued_qty) - flt(h.returned_qty):
				frappe.throw(
					_("{0}: say which {1} of its units this is for, in Serial Nos: {2}.").format(
						label, frappe.format(qty), ", ".join(names.values())
					),
					title=_("Which Units?"),
				)


def log_inspection(doc, method=None):
	"""A submitted inspection is in the history of each unit it covered."""
	for row in doc.get("holdings") or []:
		holding = row.get("ppe_assignment_item")
		if not holding:
			continue
		keys = {s.casefold() for s in parse(row.serial_nos)}
		for u in available_units(holding):
			if keys and u.serial_no.casefold() not in keys:
				continue
			unit = frappe.get_doc(UNIT, u.name)
			result = " · ".join(filter(None, [row.condition, row.action if row.action != "None" else None, row.remarks]))
			add_event(unit, _("Inspected"), doc, unit.status, unit.status, result)
			save_unit(unit)


def exit_lines(doc, method=None):
	"""Exit clearance lines list the numbers still out."""
	for d in doc.get("items") or []:
		if d.get("ppe_assignment_item"):
			d.serial_nos = join([u.serial_no for u in units_of(d.ppe_assignment_item, HELD_STATUSES)]) or None
