app_name = "maghfira_healthcare"
app_title = "Maghfira Healthcare"
app_publisher = "Maghfira Healthcare"
app_description = "Reception booking and multi-service billing for Marley Healthcare"
app_email = ""
app_license = "GNU General Public License v3"

required_apps = ["erpnext", "healthcare"]

before_migrate = "maghfira_healthcare.migrate.before_migrate"
after_migrate = "maghfira_healthcare.migrate.after_migrate"

doctype_js = {
	"Healthcare Practitioner": "public/js/healthcare_practitioner.js",
}

permission_query_conditions = {
	"Reception Booking": "maghfira_healthcare.security.reception_booking_query",
	"Sales Invoice": "maghfira_healthcare.security.sales_invoice_query",
}

has_permission = {
	"Reception Booking": "maghfira_healthcare.security.reception_booking_permission",
	"Sales Invoice": "maghfira_healthcare.security.sales_invoice_permission",
}

doc_events = {
	"Patient": {
		"before_validate": "maghfira_healthcare.events.patient.validate_unique_mobile",
	},
	"Healthcare Service Unit": {
		"validate": "maghfira_healthcare.staff_discounts.validate_unit_discounts",
	},
	"Healthcare Practitioner": {
		"validate": "maghfira_healthcare.events.healthcare_practitioner.validate_revenue_percentages",
	},
	"Sales Invoice": {
		"before_save": "maghfira_healthcare.events.sales_invoice.force_reception_cash_account",
		"on_submit": "maghfira_healthcare.events.sales_invoice.update_reception_booking",
		"on_cancel": "maghfira_healthcare.events.sales_invoice.update_reception_booking",
		"on_update_after_submit": "maghfira_healthcare.events.sales_invoice.update_reception_booking",
	},
	"Payment Entry": {
		"on_submit": "maghfira_healthcare.events.sales_invoice.update_bookings_from_payment_entry",
		"on_cancel": "maghfira_healthcare.events.sales_invoice.update_bookings_from_payment_entry",
	}
}
