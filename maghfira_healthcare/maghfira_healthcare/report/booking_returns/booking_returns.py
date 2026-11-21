import frappe
from frappe import _
from frappe.utils import flt, getdate
from maghfira_healthcare.security import add_laboratory_condition


def execute(filters=None):
	filters = frappe._dict(filters or {})
	_validate_filters(filters)
	data = _get_data(filters)
	summary = [
		{"label": "عدد عمليات المرتجع", "value": len(data), "datatype": "Int", "indicator": "Red"},
		{
			"label": "إجمالي المبالغ المرتجعة",
			"value": sum(flt(row.returned_amount) for row in data),
			"datatype": "Currency",
			"indicator": "Red",
		},
	]
	return _get_columns(), data, None, None, summary


def _validate_filters(filters):
	for fieldname in ("company", "from_date", "to_date"):
		if not filters.get(fieldname):
			frappe.throw(_("{0} is required").format(_(fieldname.replace("_", " ").title())))
	if getdate(filters.from_date) > getdate(filters.to_date):
		frappe.throw(_("From Date cannot be after To Date"))


def _get_data(filters):
	conditions = [
		"booking.company = %(company)s",
		"booking.status = 'Cancelled'",
		"date(coalesce(booking.cancelled_at, booking.modified)) between %(from_date)s and %(to_date)s",
	]
	values = {
		"company": filters.company,
		"from_date": filters.from_date,
		"to_date": filters.to_date,
		"refund_pattern": "[Reception Booking Refund:%",
	}
	if filters.patient:
		conditions.append("booking.patient = %(patient)s")
		values["patient"] = filters.patient
	add_laboratory_condition(conditions, values, "booking.service_unit")

	cancelled = frappe.db.sql(
		f"""
		select
			'إلغاء خدمة' as return_type,
			coalesce(booking.cancelled_at, booking.modified) as cancelled_at,
			booking.name as booking,
			booking.booking_date,
			booking.patient,
			booking.patient_name,
			coalesce(
				(
					select return_invoice.name
					from `tabSales Invoice` return_invoice
					where return_invoice.return_against = booking.ref_sales_invoice
						and return_invoice.docstatus = 1
					order by return_invoice.creation desc
					limit 1
				),
				booking.ref_sales_invoice
			) as sales_invoice,
			booking.cancelled_by,
			booking.cancellation_reason,
			ifnull(booking.cancelled_paid_amount, 0) as returned_amount,
			group_concat(
				coalesce(service.description, service.appointment_type)
				order by service.idx separator '، '
			) as services
		from `tabReception Booking` booking
		left join `tabReception Booking Service` service on service.parent = booking.name
		where {' and '.join(conditions)}
		group by
			booking.name, booking.cancelled_at, booking.modified, booking.booking_date,
			booking.patient, booking.patient_name, booking.ref_sales_invoice,
			booking.cancelled_by, booking.cancellation_reason,
			booking.total
		order by cancelled_at desc, booking.name
		""",
		values,
		as_dict=True,
	)

	refund_conditions = [
		"journal.company = %(company)s",
		"journal.docstatus = 1",
		"journal.posting_date between %(from_date)s and %(to_date)s",
		"journal.user_remark like %(refund_pattern)s",
	]
	if filters.patient:
		refund_conditions.append("booking.patient = %(patient)s")
	add_laboratory_condition(refund_conditions, values, "booking.service_unit")
	partial_refunds = frappe.db.sql(
		f"""
		select
			'مرتجع دفعة مع بقاء الخدمة' as return_type,
			journal.creation as cancelled_at,
			booking.name as booking,
			booking.booking_date,
			booking.patient,
			booking.patient_name,
			booking.ref_sales_invoice as sales_invoice,
			journal.owner as cancelled_by,
			journal.user_remark as cancellation_reason,
			max(cash.credit_in_account_currency) as returned_amount,
			group_concat(
				coalesce(service.description, service.appointment_type)
				order by service.idx separator '، '
			) as services
		from `tabJournal Entry` journal
		inner join `tabJournal Entry Account` receivable
			on receivable.parent = journal.name
			and receivable.reference_type = 'Sales Invoice'
			and ifnull(receivable.reference_name, '') != ''
		inner join `tabReception Booking` booking
			on booking.ref_sales_invoice = receivable.reference_name
		inner join `tabJournal Entry Account` cash
			on cash.parent = journal.name
			and cash.credit_in_account_currency > 0
		inner join `tabAccount` cash_account
			on cash_account.name = cash.account
			and cash_account.root_type = 'Asset'
			and cash_account.account_type in ('Cash', 'Bank')
		left join `tabReception Booking Service` service on service.parent = booking.name
		where {' and '.join(refund_conditions)}
		group by journal.name, journal.creation, journal.posting_date, journal.owner,
			journal.user_remark, booking.name, booking.booking_date, booking.patient,
			booking.patient_name, booking.ref_sales_invoice
		order by cancelled_at desc
		""",
		values,
		as_dict=True,
	)
	return sorted(
		cancelled + partial_refunds,
		key=lambda row: (row.cancelled_at, row.booking),
		reverse=True,
	)


def _get_columns():
	return [
		{"label": "نوع المرتجع", "fieldname": "return_type", "fieldtype": "Data", "width": 170},
		{"label": "تاريخ ووقت الإلغاء", "fieldname": "cancelled_at", "fieldtype": "Datetime", "width": 160},
		{"label": "الحجز", "fieldname": "booking", "fieldtype": "Link", "options": "Reception Booking", "width": 165},
		{"label": "تاريخ الحجز", "fieldname": "booking_date", "fieldtype": "Date", "width": 105},
		{"label": "المريض", "fieldname": "patient_name", "fieldtype": "Data", "width": 170},
		{"label": "الخدمات", "fieldname": "services", "fieldtype": "Data", "width": 230},
		{"label": "قيمة المرتجع", "fieldname": "returned_amount", "fieldtype": "Currency", "width": 125},
		{"label": "فاتورة المبيعات الملغاة", "fieldname": "sales_invoice", "fieldtype": "Link", "options": "Sales Invoice", "width": 180},
		{"label": "تم الإلغاء بواسطة", "fieldname": "cancelled_by", "fieldtype": "Link", "options": "User", "width": 165},
		{"label": "سبب الإلغاء", "fieldname": "cancellation_reason", "fieldtype": "Data", "width": 220},
	]
