import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.property_setter.property_setter import make_property_setter


def _ensure_laboratory_administrator_role():
	"""Create the billing rate-management role without restoring the lab module."""
	if frappe.db.exists("Role", "Laboratory Administrator"):
		return
	frappe.get_doc(
		{
			"doctype": "Role",
			"role_name": "Laboratory Administrator",
			"desk_access": 1,
		}
	).insert(ignore_permissions=True)


def _ensure_reception_service_price_editor_role():
	"""Create an assignable role that grants service-rate editing only."""
	role_name = "Reception Service Price Editor"
	if frappe.db.exists("Role", role_name):
		return
	frappe.get_doc(
		{
			"doctype": "Role",
			"role_name": role_name,
			"desk_access": 1,
		}
	).insert(ignore_permissions=True)


def _ensure_custom_fields():
	create_custom_fields(
		{
			"Patient": [
				{
					"fieldname": "custom_locality",
					"fieldtype": "Data",
					"label": "البلد",
					"insert_after": "last_name",
					"in_quick_entry": 1,
				},
				{
					"fieldname": "custom_full_address",
					"fieldtype": "Small Text",
					"label": "العنوان بالكامل",
					"insert_after": "custom_locality",
					"in_quick_entry": 1,
				},
				{
					"fieldname": "custom_staff_category", "fieldtype": "Select",
					"label": "فئة خصم المريض", "options": "عادي\nمن العاملين\nمن أبناء العاملين",
					"default": "عادي", "insert_after": "custom_full_address", "in_quick_entry": 1,
				},
			],
			"Healthcare Service Unit": [
				{
					"fieldname": "custom_staff_discount_section", "fieldtype": "Section Break",
					"label": "خصومات العاملين وأبناء العاملين", "insert_after": "healthcare_service_unit_name",
				},
				{
					"fieldname": "custom_staff_discount_percent", "fieldtype": "Percent",
					"label": "نسبة خصم العاملين", "default": "0", "insert_after": "custom_staff_discount_section",
				},
				{
					"fieldname": "custom_staff_children_discount_percent", "fieldtype": "Percent",
					"label": "نسبة خصم أبناء العاملين", "default": "0", "insert_after": "custom_staff_discount_percent",
				},
			],
			"Healthcare Practitioner": [
				{
					"fieldname": "custom_revenue_share_section",
					"fieldtype": "Section Break",
					"label": "نسب إيراد الخدمات",
					"insert_after": "practitioner_name",
				},
				{
					"fieldname": "custom_service_revenue_shares",
					"fieldtype": "Table",
					"label": "نسب الطبيب حسب الخدمة",
					"options": "Practitioner Service Revenue Share",
					"insert_after": "custom_revenue_share_section",
				},
				{
					"fieldname": "custom_doctor_revenue_percentage",
					"fieldtype": "Percent",
					"label": "نسبة الطبيب",
					"default": "0",
					"insert_after": "custom_service_revenue_shares",
					"hidden": 1,
				},
				{
					"fieldname": "custom_revenue_share_column",
					"fieldtype": "Column Break",
					"insert_after": "custom_doctor_revenue_percentage",
					"hidden": 1,
				},
				{
					"fieldname": "custom_center_revenue_percentage",
					"fieldtype": "Percent",
					"label": "نسبة المركز / المستشفى",
					"default": "100",
					"insert_after": "custom_revenue_share_column",
					"hidden": 1,
				},
			],
			"Reception Booking": [
				{
					"fieldname": "custom_patient_booking_history_section",
					"fieldtype": "Section Break",
					"label": "حجوزات المريض خلال آخر 60 يومًا",
					"insert_after": "customer",
					"depends_on": "eval:doc.patient",
				},
				{
					"fieldname": "custom_patient_booking_history_html",
					"fieldtype": "HTML",
					"label": "حجوزات المريض خلال آخر 60 يومًا",
					"insert_after": "custom_patient_booking_history_section",
					"depends_on": "eval:doc.patient",
				},
			],
			"User": [
				{
					"fieldname": "custom_reception_payment_defaults_section",
					"fieldtype": "Section Break",
					"label": "الإعدادات الافتراضية لحجز الاستقبال",
					"insert_after": "time_zone",
				},
				{
					"fieldname": "custom_default_reception_mode_of_payment",
					"fieldtype": "Link",
					"label": "طريقة الدفع الافتراضية",
					"options": "Mode of Payment",
					"insert_after": "custom_reception_payment_defaults_section",
				},
				{
					"fieldname": "custom_reception_payment_defaults_column",
					"fieldtype": "Column Break",
					"insert_after": "custom_default_reception_mode_of_payment",
				},
				{
					"fieldname": "custom_default_reception_cash_account",
					"fieldtype": "Link",
					"label": "حساب الخزنة / البنك الافتراضي",
					"options": "Account",
					"insert_after": "custom_reception_payment_defaults_column",
				},
				{
					"fieldname": "custom_laboratory_service_unit",
					"fieldtype": "Link",
					"label": "وحدة خدمات معمل التحاليل",
					"options": "Healthcare Service Unit",
					"insert_after": "custom_default_reception_cash_account",
					"description": "تحدد نطاق البيانات المسموح لمستخدم Laboratory Administrator بعرضه.",
				},
			]
		},
		update=True,
	)


def _remove_service_cost_customizations():
	for custom_field in (
		"Appointment Type-custom_service_cost",
		"Appointment Type-custom_is_doctor_consultation",
	):
		if frappe.db.exists("Custom Field", custom_field):
			frappe.delete_doc("Custom Field", custom_field, ignore_permissions=True, force=True)
	if frappe.db.exists("Report", "Doctor Revenue With Service Cost"):
		frappe.delete_doc(
			"Report",
			"Doctor Revenue With Service Cost",
			ignore_permissions=True,
			force=True,
		)


def _remove_laboratory_customizations():
	"""Remove the laboratory prototype introduced after the v75 baseline."""
	for doctype, name in (
		("Desktop Icon", "Laboratory"),
		("Workspace Sidebar", "Laboratory"),
		("Workspace", "Laboratory"),
	):
		if frappe.db.exists(doctype, name):
			frappe.delete_doc(doctype, name, ignore_permissions=True, force=True)

	for doctype in (
		"Maghfira Lab Test",
		"Maghfira Lab Reference Range",
		"Maghfira Lab Test Group",
		"Maghfira Lab Work Group",
		"Maghfira Lab Branch",
		"Maghfira Lab Unit",
	):
		if frappe.db.exists("DocType", doctype):
			frappe.delete_doc("DocType", doctype, ignore_permissions=True, force=True)

	if frappe.db.exists("Module Def", "Laboratory"):
		frappe.delete_doc("Module Def", "Laboratory", ignore_permissions=True, force=True)


def _repair_patient_mobile_unique_override():
	"""Override native/custom uniqueness; our Patient hook guards new duplicates.

	Updating only an existing setter misses native DocField uniqueness, and a
	setter with the wrong property_type can interpret the string '0' as true.
	Use Frappe's supported setter API to replace this exact override with a
	DocField/Check value, without changing patient data or database indexes.
	"""
	make_property_setter(
		"Patient", "mobile", "unique", 0, "Check",
		validate_fields_for_doctype=False,
	)
	frappe.clear_cache(doctype="Patient")
	field = frappe.get_meta("Patient", cached=False).get_field("mobile")
	if not field or field.unique:
		frappe.throw("تعذر تعطيل إعداد Unique لحقل Patient.mobile. لم يتم تعديل بيانات المرضى.")


def before_migrate():
	"""Create custom-field metadata before schema synchronization adds columns."""
	_repair_patient_mobile_unique_override()
	_remove_laboratory_customizations()
	_remove_service_cost_customizations()
	_ensure_laboratory_administrator_role()
	_ensure_reception_service_price_editor_role()
	# The custom Healthcare Practitioner table field references this child
	# DocType, so register it before Custom Field validation runs.
	frappe.reload_doc(
		"maghfira_healthcare",
		"doctype",
		"practitioner_service_revenue_share",
		force=True,
	)
	_ensure_custom_fields()


def after_migrate():
	"""Backfill the explicit creator field after DocType schema synchronization."""
	_repair_patient_mobile_unique_override()
	_ensure_laboratory_administrator_role()
	_ensure_reception_service_price_editor_role()
	_ensure_custom_fields()

	# The filesystem folder uses an ASCII name while the Print Format itself has
	# an Arabic name. Explicitly reload it so bench migrate always installs (or
	# updates) the A4 format instead of relying on name-based discovery.
	frappe.reload_doc(
		"maghfira_healthcare",
		"print_format",
		"reception_booking_sales_invoice_a4",
		force=True,
	)
	frappe.reload_doc(
		"maghfira_healthcare",
		"print_format",
		"reception_booking_receipt",
		force=True,
	)
	# Keep the live Report records aligned with their standard JSON definitions.
	# Older site metadata could keep these as prepared reports and continue showing
	# a previously generated result after their collection SQL was updated.
	for report_name in ("center_revenue", "doctor_revenue_statement"):
		frappe.reload_doc(
			"maghfira_healthcare",
			"report",
			report_name,
			force=True,
		)
	if frappe.db.exists("DocType", "Prepared Report"):
		frappe.db.delete(
			"Prepared Report",
			{"report_name": ["in", ["Center Revenue", "Doctor Revenue Statement"]]},
		)

	# Permissions edited from Customize Form are stored as Custom DocPerm rows and
	# override the permissions shipped with the DocType.  Keep this app's role
	# matrix authoritative so Healthcare Administrator can create bookings.
	frappe.db.delete("Custom DocPerm", {"parent": "Reception Booking"})

	if not frappe.db.table_exists("Reception Booking"):
		return
	if not frappe.db.has_column("Reception Booking", "created_by"):
		return

	frappe.db.sql(
		"""
		UPDATE `tabReception Booking`
		SET created_by = owner
		WHERE IFNULL(created_by, '') = ''
		"""
	)
	# A pre-0.9 payment dialog saved payment values before invoice creation. Reset
	# those unaccounted values; successful payments always have an invoice link.
	frappe.db.sql(
		"""
		UPDATE `tabReception Booking`
		SET status = 'Cancelled',
			invoiced = 0,
			paid_amount = 0,
			outstanding_amount = 0
		WHERE cancelled_at IS NOT NULL
			OR IFNULL(cancelled_by, '') != ''
			OR IFNULL(cancellation_reason, '') != ''
		"""
	)
	frappe.db.sql(
		"""
		UPDATE `tabReception Booking`
		SET paid_amount = 0,
			outstanding_amount = total,
			status = 'Unpaid'
		WHERE IFNULL(invoiced, 0) = 0
			AND status != 'Cancelled'
			AND cancelled_at IS NULL
			AND IFNULL(cancelled_by, '') = ''
			AND IFNULL(cancellation_reason, '') = ''
		"""
	)
