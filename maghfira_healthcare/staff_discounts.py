import frappe
from frappe import _
from frappe.utils import flt


RATE_FIELDS = ("custom_staff_discount_percent", "custom_staff_children_discount_percent")


def validate_unit_discounts(doc, method=None):
	before = doc.get_doc_before_save()
	for field in RATE_FIELDS:
		value = flt(doc.get(field))
		if not 0 <= value <= 100:
			frappe.throw(_("Discount percentage must be between 0 and 100"))
		previous = flt(before.get(field)) if before else 0
		if value != previous and not {"Accounts Manager", "System Manager"}.intersection(frappe.get_roles()):
			frappe.throw(_("Only Accounts Manager or System Manager can configure staff discounts"), exc=frappe.PermissionError)


def get_discount(patient, service_unit=None):
	category = frappe.db.get_value("Patient", patient, "custom_staff_category") or "عادي"
	field = {"من العاملين": RATE_FIELDS[0], "من أبناء العاملين": RATE_FIELDS[1]}.get(category)
	rate = flt(frappe.db.get_value("Healthcare Service Unit", service_unit, field)) if field and service_unit else 0
	if not 0 <= rate <= 100:
		frappe.throw(_("Discount percentage must be between 0 and 100"))
	return {"category": category, "percentage": rate}


@frappe.whitelist()
def get_booking_discount(patient=None, service_unit=None):
	if not frappe.has_permission("Reception Booking", "read"):
		frappe.throw(_("Not permitted"), exc=frappe.PermissionError)
	if not patient:
		return {"category": "عادي", "percentage": 0}
	frappe.get_doc("Patient", patient).check_permission("read")
	return get_discount(patient, service_unit)
