import frappe
from frappe import _
from frappe.utils import flt, getdate
from maghfira_healthcare.security import get_laboratory_service_unit, is_laboratory_restricted


def execute(filters=None):
	filters = frappe._dict(filters or {})
	_validate_filters(filters)
	entries = _get_gl_entries(filters)
	context = _get_booking_context(entries, filters.cash_account)
	laboratory_unit = get_laboratory_service_unit() if is_laboratory_restricted() else None

	incoming = []
	for entry in entries:
		booking = context.bookings.get(context.invoice_by_entry.get(_entry_key(entry)))
		mode_of_payment = context.mode_by_entry.get(_entry_key(entry)) or ""

		if filters.mode_of_payment and mode_of_payment != filters.mode_of_payment:
			continue
		if filters.service_unit and (not booking or booking.service_unit != filters.service_unit):
			continue
		if laboratory_unit is not None and (not booking or booking.service_unit != laboratory_unit):
			continue

		common = {
			"service_unit": booking.service_unit if booking else "",
			"posting_date": entry.posting_date,
			"voucher_no": entry.voucher_no,
			"mode_of_payment": mode_of_payment,
			"remarks": entry.remarks or "",
		}
		net_amount = flt(entry.debit) - flt(entry.credit)
		# Ordinary cash expenses are outside this reception collection report.
		# Include a credit only when it is traceable to a booking refund.
		if net_amount < -0.005 and not booking:
			continue
		if abs(net_amount) > 0.005:
			incoming.append(
				{
					**common,
					"receipt_no": booking.name if booking else entry.voucher_no,
					"patient": booking.patient_name if booking else "",
					"service": context.services_by_booking.get(booking.name, "") if booking else "",
					"amount": net_amount,
				}
			)

	data = _format_incoming(incoming)
	summary = [
		{
			"label": "إجمالي المحصل",
			"value": sum(flt(row["amount"]) for row in incoming),
			"datatype": "Currency",
			"indicator": "Green",
		},
	]
	return _get_columns(), data, None, None, summary


def _validate_filters(filters):
	for fieldname in ("company", "from_date", "to_date", "cash_account"):
		if not filters.get(fieldname):
			frappe.throw(_("{0} is required").format(_(fieldname.replace("_", " ").title())))
	if getdate(filters.from_date) > getdate(filters.to_date):
		frappe.throw(_("From Date cannot be after To Date"))

	account = frappe.db.get_value(
		"Account", filters.cash_account, ["company", "root_type", "account_type", "is_group"], as_dict=True
	)
	if (
		not account
		or account.company != filters.company
		or account.root_type != "Asset"
		or account.account_type not in {"Cash", "Bank"}
		or account.is_group
	):
		frappe.throw(_("Select a ledger Cash or Bank account for the selected company"))


def _get_gl_entries(filters):
	return frappe.db.sql(
		"""
		select
			posting_date, voucher_type, voucher_no,
			sum(debit) as debit, sum(credit) as credit,
			max(remarks) as remarks
		from `tabGL Entry`
		where company = %(company)s
			and account = %(cash_account)s
			and posting_date between %(from_date)s and %(to_date)s
			and docstatus = 1
			and ifnull(is_cancelled, 0) = 0
		group by posting_date, voucher_type, voucher_no
		having abs(sum(debit) - sum(credit)) > 0.005
		order by posting_date, voucher_no
		""",
		filters,
		as_dict=True,
	)


def _get_account_balances(filters):
	row = frappe.db.sql(
		"""
		select
			sum(
				case when posting_date < %(from_date)s
				then debit - credit else 0 end
			) as opening_balance,
			sum(
				case when posting_date between %(from_date)s and %(to_date)s
				then debit else 0 end
			) as period_debit,
			sum(
				case when posting_date between %(from_date)s and %(to_date)s
				then credit else 0 end
			) as period_credit,
			sum(
				case when posting_date <= %(to_date)s
				then debit - credit else 0 end
			) as closing_balance
		from `tabGL Entry`
		where company = %(company)s
			and account = %(cash_account)s
			and docstatus = 1
			and ifnull(is_cancelled, 0) = 0
		""",
		filters,
		as_dict=True,
	)[0]
	for fieldname in ("opening_balance", "period_debit", "period_credit", "closing_balance"):
		row[fieldname] = flt(row.get(fieldname))
	return row


def _entry_key(entry):
	return (entry.voucher_type, entry.voucher_no)


def _get_booking_context(entries, cash_account):
	context = frappe._dict(
		bookings={}, invoice_by_entry={}, mode_by_entry={}, services_by_booking={}
	)
	sales_invoices = {row.voucher_no for row in entries if row.voucher_type == "Sales Invoice"}
	payment_entries = {row.voucher_no for row in entries if row.voucher_type == "Payment Entry"}
	journal_entries = {row.voucher_no for row in entries if row.voucher_type == "Journal Entry"}

	for invoice in sales_invoices:
		context.invoice_by_entry[("Sales Invoice", invoice)] = invoice

	if payment_entries:
		for payment in frappe.get_all(
			"Payment Entry",
			filters={"name": ["in", list(payment_entries)]},
			fields=["name", "mode_of_payment"],
		):
			context.mode_by_entry[("Payment Entry", payment.name)] = payment.mode_of_payment or ""
		for reference in frappe.get_all(
			"Payment Entry Reference",
			filters={"parent": ["in", list(payment_entries)], "reference_doctype": "Sales Invoice"},
			fields=["parent", "reference_name"],
		):
			context.invoice_by_entry[("Payment Entry", reference.parent)] = reference.reference_name
			sales_invoices.add(reference.reference_name)

	if journal_entries:
		for reference in frappe.get_all(
			"Journal Entry Account",
			filters={
				"parent": ["in", list(journal_entries)],
				"reference_type": "Sales Invoice",
				"reference_name": ["is", "set"],
			},
			fields=["parent", "reference_name"],
		):
			context.invoice_by_entry[("Journal Entry", reference.parent)] = reference.reference_name
			context.mode_by_entry[("Journal Entry", reference.parent)] = _("Refund")
			sales_invoices.add(reference.reference_name)

	if sales_invoices:
		for invoice in frappe.get_all(
			"Sales Invoice",
			filters={"name": ["in", list(sales_invoices)], "return_against": ["is", "set"]},
			fields=["name", "return_against"],
		):
			context.invoice_by_entry[("Sales Invoice", invoice.name)] = invoice.return_against
			sales_invoices.add(invoice.return_against)

	if sales_invoices:
		for payment in frappe.get_all(
			"Sales Invoice Payment",
			filters={"parent": ["in", list(sales_invoices)], "account": cash_account},
			fields=["parent", "mode_of_payment"],
		):
			context.mode_by_entry[("Sales Invoice", payment.parent)] = payment.mode_of_payment or ""

		bookings = frappe.get_all(
			"Reception Booking",
			filters={"ref_sales_invoice": ["in", list(sales_invoices)]},
			fields=["name", "ref_sales_invoice", "patient_name", "service_unit"],
		)
		for booking in bookings:
			context.bookings[booking.ref_sales_invoice] = booking

		if bookings:
			for service in frappe.get_all(
				"Reception Booking Service",
				filters={"parent": ["in", [row.name for row in bookings]]},
				fields=["parent", "appointment_type", "description"],
				order_by="idx",
			):
				label = service.description or service.appointment_type
				existing = context.services_by_booking.get(service.parent)
				context.services_by_booking[service.parent] = f"{existing}، {label}" if existing else label

	return context


def _format_incoming(incoming):
	data = []
	for index, receipt in enumerate(incoming, 1):
		data.append(
			{
				"incoming_idx": index,
				"incoming_service_unit": receipt["service_unit"],
				"incoming_receipt_no": receipt["receipt_no"],
				"incoming_patient": receipt["patient"],
				"incoming_date": receipt["posting_date"],
				"incoming_service": receipt["service"],
				"incoming_method": receipt["mode_of_payment"],
				"incoming_amount": receipt["amount"],
				"incoming_notes": receipt["remarks"],
			}
		)
	return data


def _get_columns():
	return [
		{"label": "الوارد - م", "fieldname": "incoming_idx", "fieldtype": "Int", "width": 65},
		{"label": "الوارد - الفرع", "fieldname": "incoming_service_unit", "fieldtype": "Link", "options": "Healthcare Service Unit", "width": 125},
		{"label": "الوارد - رقم الإيصال", "fieldname": "incoming_receipt_no", "fieldtype": "Data", "width": 155},
		{"label": "الوارد - المريض", "fieldname": "incoming_patient", "fieldtype": "Data", "width": 150},
		{"label": "الوارد - التاريخ", "fieldname": "incoming_date", "fieldtype": "Date", "width": 105},
		{"label": "الوارد - الخدمة", "fieldname": "incoming_service", "fieldtype": "Data", "width": 180},
		{"label": "الوارد - البيان", "fieldname": "incoming_method", "fieldtype": "Data", "width": 100},
		{"label": "الوارد - القيمة", "fieldname": "incoming_amount", "fieldtype": "Float", "precision": 2, "width": 110},
		{"label": "الوارد - الملاحظات", "fieldname": "incoming_notes", "fieldtype": "Data", "width": 180},
	]
