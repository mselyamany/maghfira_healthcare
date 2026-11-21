import frappe
from frappe import _
from frappe.utils import flt, get_first_day, get_last_day, getdate
from maghfira_healthcare.security import add_laboratory_condition


def execute(filters=None):
	filters = frappe._dict(filters or {})
	_validate_filters(filters)
	from_date, to_date = _get_period(filters.period_type, filters.period_date)
	data = _get_data(filters, from_date, to_date)

	total_revenue = sum(flt(row.collected_revenue) for row in data)
	doctor_revenue = sum(flt(row.doctor_revenue) for row in data)
	center_revenue = sum(flt(row.center_revenue) for row in data)
	summary = [
		{"label": "الفترة", "value": f"{from_date} إلى {to_date}", "datatype": "Data", "indicator": "Blue"},
		{"label": "إجمالي المحصل الفعلي", "value": total_revenue, "datatype": "Currency", "indicator": "Blue"},
		{"label": "إيراد الطبيب", "value": doctor_revenue, "datatype": "Currency", "indicator": "Green"},
		{"label": "إيراد المركز", "value": center_revenue, "datatype": "Currency", "indicator": "Orange"},
	]
	return _get_columns(), data, None, None, summary


def _validate_filters(filters):
	for fieldname in ("company", "period_type", "period_date"):
		if not filters.get(fieldname):
			frappe.throw(_("{0} is required").format(_(fieldname.replace("_", " ").title())))
	if filters.period_type not in {"يومي", "شهري"}:
		frappe.throw(_("Period Type must be Daily or Monthly"))


def _get_period(period_type, period_date):
	period_date = getdate(period_date)
	if period_type == "شهري":
		return get_first_day(period_date), get_last_day(period_date)
	return period_date, period_date


def _get_data(filters, from_date, to_date):
	conditions = [
		"invoice.company = %(company)s",
		"invoice.docstatus = 1",
		"ifnull(invoice.is_return, 0) = 0",
		"booking.status != 'Cancelled'",
		"account.root_type = 'Income'",
		"receipt.posting_date between %(from_date)s and %(to_date)s",
		"receipt.collected_amount > 0.005",
		"income_total.total > 0.005",
	]
	values = {
		"company": filters.company,
		"from_date": from_date,
		"to_date": to_date,
	}
	if filters.practitioner:
		conditions.append("coalesce(booking.practitioner, item.practitioner) = %(practitioner)s")
		values["practitioner"] = filters.practitioner
	if filters.service_unit:
		conditions.append("coalesce(booking.service_unit, item.service_unit) = %(service_unit)s")
		values["service_unit"] = filters.service_unit
	add_laboratory_condition(
		conditions, values, "coalesce(booking.service_unit, item.service_unit)"
	)

	rows = frappe.db.sql(
		f"""
		select
			receipt.posting_date as booking_date,
			booking.name as booking,
			invoice.name as sales_invoice,
			coalesce(booking.patient, invoice.patient) as patient,
			coalesce(booking.patient_name, invoice.patient_name, invoice.customer_name) as patient_name,
			coalesce(booking.service_unit, item.service_unit) as service_unit,
			coalesce(booking.practitioner, item.practitioner) as practitioner,
			coalesce(practitioner.practitioner_name, booking.practitioner_name, 'بدون طبيب') as practitioner_name,
			coalesce(service.appointment_type, item.item_code) as service,
			item.qty,
			item.base_rate as rate,
			greatest((item.base_price_list_rate * item.qty) - item.base_net_amount, 0) as discount_amount,
			abs(item.base_net_amount) as booking_revenue,
			receipt.collected_amount
				* abs(item.base_net_amount)
				/ income_total.total as collected_revenue,
			ifnull(share.service_price, 0) as configured_service_price,
			ifnull(share.doctor_percentage, 0) as doctor_percentage,
			ifnull(share.doctor_amount, 0) as doctor_amount,
			ifnull(share.center_percentage, 0) as center_percentage,
			ifnull(share.center_amount, 0) as center_amount
		from (
			select
				direct_receipt.voucher_no as invoice,
				direct_receipt.posting_date,
				direct_receipt.collected_amount
			from (
				select
					gl.voucher_no,
					gl.posting_date,
					sum(gl.debit - gl.credit) as collected_amount
				from `tabGL Entry` gl
				inner join `tabAccount` cash_account on cash_account.name = gl.account
				where gl.company = %(company)s
					and gl.voucher_type = 'Sales Invoice'
					and gl.docstatus = 1
					and ifnull(gl.is_cancelled, 0) = 0
					and cash_account.root_type = 'Asset'
					and cash_account.account_type in ('Cash', 'Bank')
				group by gl.voucher_no, gl.posting_date
				having abs(sum(gl.debit - gl.credit)) > 0.005
			) direct_receipt

			union all

			select
				reference.reference_name as invoice,
				payment_receipt.posting_date,
				payment_receipt.collected_amount
				* reference.allocated_amount / allocation.total_allocated as collected_amount
			from (
				select
					gl.voucher_no,
					gl.posting_date,
					sum(gl.debit - gl.credit) as collected_amount
				from `tabGL Entry` gl
				inner join `tabAccount` cash_account on cash_account.name = gl.account
				where gl.company = %(company)s
					and gl.voucher_type = 'Payment Entry'
					and gl.docstatus = 1
					and ifnull(gl.is_cancelled, 0) = 0
					and cash_account.root_type = 'Asset'
					and cash_account.account_type in ('Cash', 'Bank')
				group by gl.voucher_no, gl.posting_date
				having abs(sum(gl.debit - gl.credit)) > 0.005
			) payment_receipt
			inner join `tabPayment Entry Reference` reference
				on reference.parent = payment_receipt.voucher_no
				and reference.reference_doctype = 'Sales Invoice'
				and reference.docstatus = 1
			inner join (
				select parent, sum(allocated_amount) as total_allocated
				from `tabPayment Entry Reference`
				where reference_doctype = 'Sales Invoice' and docstatus = 1
				group by parent
				having sum(allocated_amount) > 0.005
			) allocation on allocation.parent = reference.parent

			union all

			select
				reference.reference_name as invoice,
				refund.posting_date,
				refund.collected_amount
			from (
				select
					gl.voucher_no,
					gl.posting_date,
					sum(gl.debit - gl.credit) as collected_amount
				from `tabGL Entry` gl
				inner join `tabAccount` cash_account on cash_account.name = gl.account
				where gl.company = %(company)s
					and gl.voucher_type = 'Journal Entry'
					and gl.docstatus = 1
					and ifnull(gl.is_cancelled, 0) = 0
					and cash_account.root_type = 'Asset'
					and cash_account.account_type in ('Cash', 'Bank')
				group by gl.voucher_no, gl.posting_date
				having sum(gl.debit - gl.credit) < -0.005
			) refund
			inner join `tabJournal Entry Account` reference
				on reference.parent = refund.voucher_no
				and reference.reference_type = 'Sales Invoice'
				and ifnull(reference.reference_name, '') != ''
		) receipt
		inner join `tabSales Invoice` invoice on invoice.name = receipt.invoice
		inner join `tabSales Invoice Item` item
			on item.parent = invoice.name
		inner join `tabAccount` account
			on account.name = item.income_account
		inner join (
			select income_item.parent, sum(abs(income_item.base_net_amount)) as total
			from `tabSales Invoice Item` income_item
			inner join `tabAccount` income_account on income_account.name = income_item.income_account
			where income_account.root_type = 'Income'
			group by income_item.parent
		) income_total on income_total.parent = invoice.name
		left join `tabReception Booking` booking
			on booking.ref_sales_invoice = coalesce(invoice.return_against, invoice.name)
		left join `tabReception Booking Service` service
			on service.parent = booking.name
			and service.idx = item.idx
		left join `tabHealthcare Practitioner` practitioner
			on practitioner.name = coalesce(booking.practitioner, item.practitioner)
		left join `tabPractitioner Service Revenue Share` share
			on share.parent = coalesce(booking.practitioner, item.practitioner)
			and share.parenttype = 'Healthcare Practitioner'
			and share.parentfield = 'custom_service_revenue_shares'
			and share.appointment_type = coalesce(service.appointment_type, item.item_code)
		where {' and '.join(conditions)}
		order by receipt.posting_date, practitioner_name, invoice.name, item.idx
		""",
		values,
		as_dict=True,
	)
	for row in rows:
		row.booking_revenue = flt(row.booking_revenue)
		row.collected_revenue = flt(row.collected_revenue)
		row.collected_ratio = (
			row.collected_revenue / row.booking_revenue if row.booking_revenue else 0
		)
		row.collected_percentage = row.collected_ratio * 100
		row.configured_service_price = flt(row.configured_service_price) or flt(row.rate)
		row.doctor_percentage = flt(row.doctor_percentage)
		row.doctor_amount = flt(row.doctor_amount)
		row.center_percentage = flt(row.center_percentage)
		row.center_amount = flt(row.center_amount)
		if not row.practitioner:
			row.calculation_method = "بدون طبيب"
			row.doctor_percentage = 0
			row.doctor_amount = 0
			row.center_percentage = 100
			row.center_amount = row.configured_service_price
			row.doctor_revenue = 0
		else:
			row.calculation_method = "توزيع سعر الخدمة"
			if not row.doctor_percentage and row.doctor_amount and row.configured_service_price:
				row.doctor_percentage = row.doctor_amount * 100 / row.configured_service_price
			row.doctor_percentage = min(100, max(0, row.doctor_percentage))
			row.doctor_amount = row.configured_service_price * row.doctor_percentage / 100
			row.center_percentage = 100 - row.doctor_percentage
			row.center_amount = row.configured_service_price - row.doctor_amount
			row.doctor_revenue = row.collected_revenue * row.doctor_percentage / 100
		row.center_revenue = row.collected_revenue - row.doctor_revenue
	return rows


def _get_columns():
	return [
		{"label": "تاريخ التحصيل", "fieldname": "booking_date", "fieldtype": "Date", "width": 110},
		{"label": "الطبيب", "fieldname": "practitioner", "fieldtype": "Link", "options": "Healthcare Practitioner", "width": 165},
		{"label": "اسم الطبيب", "fieldname": "practitioner_name", "fieldtype": "Data", "width": 145},
		{"label": "وحدة الخدمات", "fieldname": "service_unit", "fieldtype": "Link", "options": "Healthcare Service Unit", "width": 145},
		{"label": "المريض", "fieldname": "patient_name", "fieldtype": "Data", "width": 155},
		{"label": "الحجز", "fieldname": "booking", "fieldtype": "Link", "options": "Reception Booking", "width": 165},
		{"label": "فاتورة المبيعات", "fieldname": "sales_invoice", "fieldtype": "Link", "options": "Sales Invoice", "width": 165},
		{"label": "الخدمة", "fieldname": "service", "fieldtype": "Link", "options": "Appointment Type", "width": 175},
		{"label": "الكمية", "fieldname": "qty", "fieldtype": "Float", "width": 80},
		{"label": "السعر", "fieldname": "rate", "fieldtype": "Float", "precision": 2, "width": 95},
		{"label": "الخصم", "fieldname": "discount_amount", "fieldtype": "Float", "precision": 2, "width": 95},
		{"label": "نسبة التحصيل %", "fieldname": "collected_percentage", "fieldtype": "Percent", "width": 105},
		{"label": "المبلغ المحصل", "fieldname": "collected_revenue", "fieldtype": "Float", "precision": 2, "width": 115},
		{"label": "طريقة حساب الطبيب", "fieldname": "calculation_method", "fieldtype": "Data", "width": 125},
		{"label": "سعر الخدمة المسجل", "fieldname": "configured_service_price", "fieldtype": "Float", "precision": 2, "width": 120},
		{"label": "نسبة الطبيب %", "fieldname": "doctor_percentage", "fieldtype": "Percent", "width": 105},
		{"label": "قيمة الطبيب", "fieldname": "doctor_amount", "fieldtype": "Float", "precision": 2, "width": 110},
		{"label": "نسبة المركز %", "fieldname": "center_percentage", "fieldtype": "Percent", "width": 105},
		{"label": "قيمة المركز", "fieldname": "center_amount", "fieldtype": "Float", "precision": 2, "width": 110},
		{"label": "إيراد الطبيب", "fieldname": "doctor_revenue", "fieldtype": "Float", "precision": 2, "width": 110},
		{"label": "إيراد المركز", "fieldname": "center_revenue", "fieldtype": "Float", "precision": 2, "width": 110},
	]
