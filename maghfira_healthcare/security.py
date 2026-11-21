import frappe
from frappe import _


LAB_ROLE = "Laboratory Administrator"
MANAGER_ROLES = {"Accounts Manager", "System Manager"}


def is_laboratory_restricted(user=None):
	user = user or frappe.session.user
	if not user or user == "Administrator":
		return False
	roles = set(frappe.get_roles(user))
	return LAB_ROLE in roles and not roles.intersection(MANAGER_ROLES)


def get_laboratory_service_unit(user=None):
	user = user or frappe.session.user
	if not is_laboratory_restricted(user):
		return None
	fieldname = "custom_laboratory_service_unit"
	if frappe.db.has_column("User", fieldname):
		unit = frappe.db.get_value("User", user, fieldname)
		if unit:
			return unit
	for candidate in ("معمل التحاليل", "معمل التحليل", "Laboratory"):
		if frappe.db.exists("Healthcare Service Unit", candidate):
			return candidate
	return ""


def require_laboratory_service_unit(user=None):
	unit = get_laboratory_service_unit(user)
	if is_laboratory_restricted(user) and not unit:
		frappe.throw(
			_("Set Laboratory Service Unit in the Laboratory Administrator user's record"),
			title=_("Laboratory Service Unit Required"),
			exc=frappe.PermissionError,
		)
	return unit


def add_laboratory_condition(conditions, values, sql_expression, user=None):
	if not is_laboratory_restricted(user):
		return
	values["laboratory_service_unit"] = require_laboratory_service_unit(user)
	conditions.append(f"{sql_expression} = %(laboratory_service_unit)s")


def reception_booking_query(user=None):
	if not is_laboratory_restricted(user):
		return ""
	unit = get_laboratory_service_unit(user)
	if not unit:
		return "1=0"
	return f"`tabReception Booking`.`service_unit` = {frappe.db.escape(unit)}"


def reception_booking_permission(doc, user=None, permission_type=None):
	if not is_laboratory_restricted(user):
		return True
	unit = get_laboratory_service_unit(user)
	return bool(unit and doc.service_unit == unit)


def sales_invoice_query(user=None):
	if not is_laboratory_restricted(user):
		return ""
	unit = get_laboratory_service_unit(user)
	if not unit:
		return "1=0"
	escaped = frappe.db.escape(unit)
	return (
		"exists (select 1 from `tabReception Booking` laboratory_booking "
		"where laboratory_booking.ref_sales_invoice = `tabSales Invoice`.name "
		f"and laboratory_booking.service_unit = {escaped})"
	)


def sales_invoice_permission(doc, user=None, permission_type=None):
	if not is_laboratory_restricted(user):
		return True
	unit = get_laboratory_service_unit(user)
	return bool(
		unit
		and frappe.db.exists(
			"Reception Booking", {"ref_sales_invoice": doc.name, "service_unit": unit}
		)
	)


def filter_laboratory_invoices(invoices, user=None):
	if not is_laboratory_restricted(user) or not invoices:
		return invoices
	unit = require_laboratory_service_unit(user)
	allowed = set(
		frappe.get_all(
			"Reception Booking",
			filters={
				"ref_sales_invoice": ["in", [row.name for row in invoices]],
				"service_unit": unit,
			},
			pluck="ref_sales_invoice",
		)
	)
	return [row for row in invoices if row.name in allowed]
