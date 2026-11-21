import frappe
from frappe.utils import flt


def force_reception_cash_account(doc, method=None):
	"""Override the Mode of Payment default with the account selected at reception."""
	if not doc.is_pos or not doc.payments:
		return
	payment_accounts = doc.flags.get("maghfira_payment_accounts")
	if payment_accounts:
		for index, payment in enumerate(doc.payments):
			if index < len(payment_accounts):
				payment.account = payment_accounts[index]
		return

	cash_account = doc.flags.get("maghfira_cash_account")
	if not cash_account:
		booking_name = next(
			(
				row.reference_dn
				for row in doc.items
				if row.get("reference_dt") == "Reception Booking" and row.get("reference_dn")
			),
			None,
		)
		if booking_name:
			cash_account = frappe.db.get_value("Reception Booking", booking_name, "cash_account")

	if cash_account:
		for payment in doc.payments:
			payment.account = cash_account


def get_payment_status(total, outstanding):
	total = flt(total)
	outstanding = max(flt(outstanding), 0)
	if outstanding <= 0:
		return "Paid"
	if outstanding < total:
		return "Partly Paid"
	return "Unpaid"


def update_reception_booking(doc, method=None):
	"""Synchronize booking payment state with a submitted/cancelled invoice."""
	if doc.is_return:
		return

	booking_names = {
		row.reference_dn
		for row in doc.items
		if row.get("reference_dt") == "Reception Booking" and row.get("reference_dn")
	}
	for booking_name in booking_names:
		if not frappe.db.exists("Reception Booking", booking_name):
			continue

		if method == "on_cancel":
			total = flt(frappe.db.get_value("Reception Booking", booking_name, "total"))
			values = {
				"invoiced": 0,
				"status": "Unpaid",
				"paid_amount": 0,
				"outstanding_amount": total,
				"ref_sales_invoice": None,
			}
		else:
			total = flt(doc.grand_total)
			outstanding = max(flt(doc.outstanding_amount), 0)
			values = {
				"invoiced": 1,
				"status": get_payment_status(total, outstanding),
				"paid_amount": max(total - outstanding, 0),
				"outstanding_amount": outstanding,
				"ref_sales_invoice": doc.name,
			}

		frappe.db.set_value("Reception Booking", booking_name, values, update_modified=False)


def update_bookings_from_payment_entry(doc, method=None):
	"""Refresh booking state after payments are allocated or cancelled."""
	invoice_names = {
		row.reference_name
		for row in doc.references
		if row.reference_doctype == "Sales Invoice" and row.reference_name
	}
	for invoice_name in invoice_names:
		if not frappe.db.exists("Sales Invoice", invoice_name):
			continue
		invoice = frappe.get_doc("Sales Invoice", invoice_name)
		update_reception_booking(invoice, "on_update_after_submit")
