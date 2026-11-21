import frappe
from frappe import _
from frappe.utils import flt

from maghfira_healthcare.security import add_laboratory_condition


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if not filters.company:
		frappe.throw(_("Company is required"))
	data = _get_data(filters)
	summary = [
		{"label": "عدد الخدمات", "value": len(data), "datatype": "Int", "indicator": "Blue"},
		{
			"label": "إجمالي أسعار الخدمات",
			"value": sum(flt(row.service_price) for row in data),
			"datatype": "Currency",
			"indicator": "Green",
		},
	]
	return _get_columns(), data, None, None, summary


def _get_data(filters):
	conditions = []
	values = {}
	if filters.service_unit:
		conditions.extend(
			[
				"service.dt = 'Healthcare Service Unit'",
				"service.dn = %(service_unit)s",
			]
		)
		values["service_unit"] = filters.service_unit
	if filters.appointment_type:
		conditions.append("appointment_type.name = %(appointment_type)s")
		values["appointment_type"] = filters.appointment_type
	add_laboratory_condition(conditions, values, "service.dn")
	where_clause = f"where {' and '.join(conditions)}" if conditions else ""

	return frappe.db.sql(
		f"""
		select
			appointment_type.name as appointment_type,
			appointment_type.allow_booking_for,
			appointment_type.default_duration,
			service.dt as applies_to,
			service.dn as service_unit,
			service.op_consulting_charge_item as billing_item,
			ifnull(service.op_consulting_charge, 0) as service_price
		from `tabAppointment Type` appointment_type
		inner join `tabAppointment Type Service Item` service
			on service.parent = appointment_type.name
			and service.parenttype = 'Appointment Type'
		{where_clause}
		order by appointment_type.name, service.idx
		""",
		values,
		as_dict=True,
	)


def _get_columns():
	return [
		{"label": "الخدمة", "fieldname": "appointment_type", "fieldtype": "Link", "options": "Appointment Type", "width": 220},
		{"label": "الحجز على", "fieldname": "allow_booking_for", "fieldtype": "Data", "width": 120},
		{"label": "نوع النطاق", "fieldname": "applies_to", "fieldtype": "Data", "width": 150},
		{"label": "وحدة الخدمات", "fieldname": "service_unit", "fieldtype": "Dynamic Link", "options": "applies_to", "width": 190},
		{"label": "بند الفوترة", "fieldname": "billing_item", "fieldtype": "Link", "options": "Item", "width": 180},
		{"label": "سعر الخدمة", "fieldname": "service_price", "fieldtype": "Currency", "width": 130},
		{"label": "المدة بالدقائق", "fieldname": "default_duration", "fieldtype": "Int", "width": 120},
	]
