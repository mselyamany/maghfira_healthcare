import frappe
from frappe import _
from frappe.utils import flt, getdate
from maghfira_healthcare.security import add_laboratory_condition


def execute(filters=None):
	filters = frappe._dict(filters or {})
	_validate_filters(filters)
	data = _get_data(filters)

	total_invoiced = sum(flt(row.invoiced_amount) for row in data)
	debtor_collected = sum(flt(row.collected_amount) for row in data)
	total_debt = sum(flt(row.outstanding_amount) for row in data)
	summary = [
		{"label": "عدد المرضى المدينين", "value": len(data), "datatype": "Int", "indicator": "Red"},
		{
			"label": "عدد الفواتير المفتوحة",
			"value": sum(int(row.invoice_count or 0) for row in data),
			"datatype": "Int",
			"indicator": "Orange",
		},
		{"label": "إجمالي الفواتير", "value": total_invoiced, "datatype": "Currency", "indicator": "Blue"},
		{
			"label": "المحصل من الفواتير المدينة",
			"value": debtor_collected,
			"datatype": "Currency",
			"indicator": "Blue",
		},
		{"label": "إجمالي المديونية", "value": total_debt, "datatype": "Currency", "indicator": "Red"},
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
		"invoice.company = %(company)s",
		"invoice.docstatus = 1",
		"ifnull(invoice.is_return, 0) = 0",
		"invoice.posting_date <= %(to_date)s",
		"ifnull(invoice.patient, '') != ''",
		"abs(invoice.base_grand_total) > 0",
		"abs(invoice.outstanding_amount * invoice.conversion_rate) > 0.005",
		"not exists (select 1 from `tabReception Booking` cancelled_booking "
		"where cancelled_booking.ref_sales_invoice = invoice.name "
		"and cancelled_booking.status = 'Cancelled')",
	]
	values = {
		"company": filters.company,
		"to_date": filters.to_date,
	}
	if filters.patient:
		conditions.append("invoice.patient = %(patient)s")
		values["patient"] = filters.patient
	add_laboratory_condition(
		conditions,
		values,
		"(select booking.service_unit from `tabReception Booking` booking where booking.ref_sales_invoice = invoice.name limit 1)",
	)
	return frappe.db.sql(
		f"""
		select
			invoice.patient,
			coalesce(patient.patient_name, invoice.patient_name, invoice.customer_name) as patient_name,
			patient.mobile,
			invoice.customer,
			count(distinct invoice.name) as invoice_count,
			min(invoice.posting_date) as oldest_invoice_date,
			sum(abs(invoice.base_grand_total)) as invoiced_amount,
			sum(
				income.income_amount * least(
					1,
					greatest(
						0,
						(
							abs(invoice.base_grand_total)
							- abs(invoice.outstanding_amount * invoice.conversion_rate)
						) / abs(invoice.base_grand_total)
					)
				)
			) as collected_amount,
			sum(abs(invoice.outstanding_amount * invoice.conversion_rate)) as outstanding_amount
		from `tabSales Invoice` invoice
		inner join (
			select item.parent, sum(item.base_net_amount) as income_amount
			from `tabSales Invoice Item` item
			inner join `tabAccount` account on account.name = item.income_account
			where account.root_type = 'Income'
			group by item.parent
		) income on income.parent = invoice.name
		left join `tabPatient` patient on patient.name = invoice.patient
		where {' and '.join(conditions)}
		group by invoice.patient, patient.patient_name, invoice.patient_name,
			invoice.customer_name, patient.mobile, invoice.customer
		order by outstanding_amount desc, patient_name
		""",
		values,
		as_dict=True,
	)


def _get_columns():
	return [
		{"label": "المريض", "fieldname": "patient", "fieldtype": "Link", "options": "Patient", "width": 165},
		{"label": "اسم المريض", "fieldname": "patient_name", "fieldtype": "Data", "width": 190},
		{"label": "الموبايل", "fieldname": "mobile", "fieldtype": "Data", "width": 125},
		{"label": "العميل", "fieldname": "customer", "fieldtype": "Link", "options": "Customer", "width": 165},
		{"label": "عدد الفواتير المفتوحة", "fieldname": "invoice_count", "fieldtype": "Int", "width": 145},
		{"label": "أقدم فاتورة", "fieldname": "oldest_invoice_date", "fieldtype": "Date", "width": 105},
		{"label": "إجمالي الفواتير", "fieldname": "invoiced_amount", "fieldtype": "Currency", "width": 130},
		{"label": "الإيراد المحصل", "fieldname": "collected_amount", "fieldtype": "Currency", "width": 125},
		{"label": "المديونية", "fieldname": "outstanding_amount", "fieldtype": "Currency", "width": 125},
	]
