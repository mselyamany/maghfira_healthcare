import frappe
from frappe import _
from frappe.utils import flt


def validate_revenue_percentages(doc, method=None):
	seen_services = set()
	service_units = {
		row.service_unit for row in (doc.get("practitioner_schedules") or []) if row.service_unit
	}
	for row in doc.get("custom_service_revenue_shares") or []:
		if row.appointment_type in seen_services:
			frappe.throw(_("الخدمة {0} مكررة في جدول نسب الإيراد").format(frappe.bold(row.appointment_type)))
		seen_services.add(row.appointment_type)
		if not _is_service_allowed_for_units(row.appointment_type, service_units):
			frappe.throw(
				_("الخدمة {0} غير مرتبطة بأي وحدة خدمات مسجلة لهذا الطبيب").format(
					frappe.bold(row.appointment_type)
				)
			)
		service_price = _get_service_price(row.appointment_type, service_units)
		if service_price <= 0:
			frappe.throw(
				_("لا يوجد سعر مُسجل للخدمة {0} في Appointment Type").format(
					frappe.bold(row.appointment_type)
				)
			)
		row.service_price = service_price
		doctor_percentage = flt(row.doctor_percentage)
		if not 0 <= doctor_percentage <= 100:
			frappe.throw(_("نسبة الطبيب يجب أن تكون بين 0 و100 في الصف {0}").format(row.idx))
		doctor_amount = flt(row.doctor_amount)
		if not 0 <= doctor_amount <= service_price:
			frappe.throw(
				_("قيمة الطبيب يجب أن تكون بين صفر وسعر الخدمة في الصف {0}").format(row.idx)
			)
		if doctor_percentage and doctor_amount:
			expected_amount = service_price * doctor_percentage / 100
			if abs(expected_amount - doctor_amount) > 0.01:
				frappe.throw(
					_("نسبة الطبيب وقيمته غير متطابقتين مع سعر الخدمة في الصف {0}").format(row.idx)
				)
		elif doctor_percentage:
			doctor_amount = service_price * doctor_percentage / 100
		elif doctor_amount:
			doctor_percentage = doctor_amount * 100 / service_price
		row.doctor_percentage = doctor_percentage
		row.doctor_amount = doctor_amount
		row.center_percentage = 100 - doctor_percentage
		row.center_amount = service_price - doctor_amount


def _get_service_price(appointment_type, service_units):
	filters = {
		"parent": appointment_type,
		"dt": "Healthcare Service Unit",
	}
	if service_units:
		filters["dn"] = ["in", list(service_units)]
	service_rows = frappe.get_all(
		"Appointment Type Service Item",
		filters=filters,
		fields=["op_consulting_charge", "op_consulting_charge_item"],
		order_by="idx",
	)
	price_list = frappe.db.get_value("Appointment Type", appointment_type, "price_list")
	for service_row in service_rows:
		price = flt(service_row.op_consulting_charge)
		if not price and price_list and service_row.op_consulting_charge_item:
			price = flt(
				frappe.db.get_value(
					"Item Price",
					{
						"item_code": service_row.op_consulting_charge_item,
						"price_list": price_list,
					},
					"price_list_rate",
				)
			)
		if price:
			return price
	return 0


@frappe.whitelist()
def get_service_revenue_price(appointment_type, service_units=None):
	units = set(frappe.parse_json(service_units) or [])
	return _get_service_price(appointment_type, units)


@frappe.whitelist()
def get_service_revenue_prices(appointment_types=None, service_units=None):
	units = set(frappe.parse_json(service_units) or [])
	types = list(dict.fromkeys(frappe.parse_json(appointment_types) or []))
	return {appointment_type: _get_service_price(appointment_type, units) for appointment_type in types}


def _is_service_allowed_for_units(appointment_type, service_units):
	if not service_units:
		return False
	return bool(
		frappe.db.exists(
			"Appointment Type Service Item",
			{
				"parent": appointment_type,
				"dt": "Healthcare Service Unit",
				"dn": ["in", list(service_units)],
			},
		)
	)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_services_for_practitioner_units(doctype, txt, searchfield, start, page_len, filters):
	service_units = list(
		dict.fromkeys(frappe.parse_json((filters or {}).get("service_units")) or [])
	)
	if not service_units:
		return []

	rows = frappe.get_all(
		"Appointment Type Service Item",
		filters={
			"dt": "Healthcare Service Unit",
			"dn": ["in", service_units],
			"parent": ["like", f"%{txt}%"],
		},
		fields=["parent"],
		group_by="parent",
		order_by="parent",
		limit_start=start,
		limit_page_length=page_len,
	)
	return [[row.parent] for row in rows]
