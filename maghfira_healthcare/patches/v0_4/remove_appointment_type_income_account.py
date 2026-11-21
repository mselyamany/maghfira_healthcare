import frappe


def execute():
	custom_field = "Appointment Type-custom_income_account"
	if frappe.db.exists("Custom Field", custom_field):
		frappe.delete_doc("Custom Field", custom_field, ignore_permissions=True)
		frappe.clear_cache(doctype="Appointment Type")
