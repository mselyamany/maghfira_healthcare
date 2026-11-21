from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import flt, getdate

from maghfira_healthcare.security import add_laboratory_condition


def execute(filters=None):
	filters = frappe._dict(filters or {})
	_validate_filters(filters)
	patient_name = frappe.db.get_value("Patient", filters.patient, "patient_name")
	if not patient_name:
		frappe.throw(_("Patient {0} does not exist").format(frappe.bold(filters.patient)))

	data = _get_bookings(filters)
	total = sum(flt(row.total) for row in data)
	paid = sum(flt(row.paid_amount) for row in data)
	outstanding = sum(flt(row.outstanding_amount) for row in data)
	summary = [
		{"label": "المريض", "value": patient_name, "datatype": "Data", "indicator": "Blue"},
		{"label": "عدد الحجوزات", "value": len(data), "datatype": "Int", "indicator": "Blue"},
		{"label": "إجمالي الحجوزات", "value": total, "datatype": "Currency", "indicator": "Orange"},
		{"label": "إجمالي المدفوع", "value": paid, "datatype": "Currency", "indicator": "Green"},
		{"label": "إجمالي المتبقي", "value": outstanding, "datatype": "Currency", "indicator": "Red"},
	]
	return _get_columns(), data, None, None, summary


def _validate_filters(filters):
	for fieldname in ("company", "patient", "from_date", "to_date"):
		if not filters.get(fieldname):
			frappe.throw(_("{0} is required").format(_(fieldname.replace("_", " ").title())))
	if getdate(filters.from_date) > getdate(filters.to_date):
		frappe.throw(_("From Date cannot be after To Date"))


def _get_bookings(filters):
	conditions = [
		"booking.company = %(company)s",
		"booking.patient = %(patient)s",
		"booking.booking_date between %(from_date)s and %(to_date)s",
		"booking.status != 'Cancelled'",
	]
	values = {
		"company": filters.company,
		"patient": filters.patient,
		"from_date": filters.from_date,
		"to_date": filters.to_date,
	}
	add_laboratory_condition(conditions, values, "booking.service_unit")
	bookings = frappe.db.sql(
		f"""
		select
			booking.name as booking,
			booking.booking_date,
			booking.service_unit,
			booking.department,
			booking.practitioner_name,
			booking.status,
			booking.mode_of_payment,
			booking.ref_sales_invoice,
			booking.total,
			booking.paid_amount,
			booking.outstanding_amount,
			booking.notes
		from `tabReception Booking` booking
		where {' and '.join(conditions)}
		order by booking.booking_date, booking.booking_time, booking.creation
		""",
		values,
		as_dict=True,
	)

	services = defaultdict(list)
	booking_names = [row.booking for row in bookings]
	if booking_names:
		for row in frappe.get_all(
			"Reception Booking Service",
			filters={"parent": ["in", booking_names]},
			fields=["parent", "appointment_type", "description"],
			order_by="idx",
		):
			label = row.description or row.appointment_type
			if label and label not in services[row.parent]:
				services[row.parent].append(label)

	status_labels = {"Unpaid": "غير مدفوع", "Partly Paid": "مدفوع جزئيًا", "Paid": "مدفوع"}
	for row in bookings:
		row.services = "، ".join(services[row.booking])
		row.booking_target = row.service_unit or row.department or row.practitioner_name or ""
		row.payment_status = status_labels.get(row.status, row.status)
		row.total = flt(row.total)
		row.paid_amount = flt(row.paid_amount)
		row.outstanding_amount = flt(row.outstanding_amount)
	return bookings


def _get_columns():
	return [
		{"label": "التاريخ", "fieldname": "booking_date", "fieldtype": "Date", "width": 105},
		{"label": "رقم الحجز", "fieldname": "booking", "fieldtype": "Link", "options": "Reception Booking", "width": 175},
		{"label": "وحدة الخدمات / الطبيب", "fieldname": "booking_target", "fieldtype": "Data", "width": 180},
		{"label": "الخدمات", "fieldname": "services", "fieldtype": "Data", "width": 220},
		{"label": "حالة الدفع", "fieldname": "payment_status", "fieldtype": "Data", "width": 115},
		{"label": "طريقة السداد", "fieldname": "mode_of_payment", "fieldtype": "Data", "width": 115},
		{"label": "فاتورة المبيعات", "fieldname": "ref_sales_invoice", "fieldtype": "Link", "options": "Sales Invoice", "width": 165},
		{"label": "الإجمالي", "fieldname": "total", "fieldtype": "Currency", "width": 115},
		{"label": "المدفوع", "fieldname": "paid_amount", "fieldtype": "Currency", "width": 115},
		{"label": "المتبقي", "fieldname": "outstanding_amount", "fieldtype": "Currency", "width": 115},
		{"label": "ملاحظات", "fieldname": "notes", "fieldtype": "Data", "width": 200},
	]
