import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, flt, getdate, now, nowdate

from erpnext.accounts.party import get_party_account
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.controllers.sales_and_purchase_return import make_return_doc

from maghfira_healthcare.security import is_laboratory_restricted, require_laboratory_service_unit
from maghfira_healthcare.staff_discounts import get_discount


class ReceptionBooking(Document):
	def before_insert(self):
		self.status = "Unpaid"
		self.created_by = frappe.session.user
		if (
			not _can_change_booking_date()
			and (not self.booking_date or getdate(self.booking_date) < getdate(nowdate()))
		):
			# List filters and route options must never prefill another date for a
			# receptionist when that date is in the past.
			self.booking_date = nowdate()
		self.set_queue_number()

	def after_insert(self):
		"""Create the submitted receivable invoice as part of booking creation."""
		self._ensure_sales_invoice()

	def on_update(self):
		"""Recreate the submitted invoice immediately after an amended booking is saved."""
		self._ensure_sales_invoice()

	def _ensure_sales_invoice(self):
		if self.status == "Cancelled" or frappe.db.get_value("Reception Booking", self.name, "invoiced"):
			return
		frappe.flags.maghfira_auto_invoice_booking = self.name
		previous_ignore_permissions = frappe.flags.get("ignore_permissions")
		frappe.flags.ignore_permissions = True
		try:
			create_sales_invoice(self.name)
		finally:
			frappe.flags.maghfira_auto_invoice_booking = None
			frappe.flags.ignore_permissions = previous_ignore_permissions
		# Keep the document being returned by the original save request intact.
		# Reloading the controller inside after_insert can make Desk lose the new
		# form route and navigate to a not-found page.
		state = frappe.db.get_value(
			"Reception Booking",
			self.name,
			["status", "invoiced", "paid_amount", "outstanding_amount", "ref_sales_invoice"],
			as_dict=True,
		)
		if state:
			self.update(state)
		if self.price_only_amendment:
			frappe.db.set_value(
				"Reception Booking", self.name, "price_only_amendment", 0, update_modified=False
			)
			self.price_only_amendment = 0

	def set_queue_number(self):
		"""Assign the next daily queue number for the selected practitioner."""
		if self.queue_number or not self.booking_date:
			return

		filters = {
			"company": self.company,
			"booking_date": self.booking_date,
			"practitioner": self.practitioner,
			"status": ["!=", "Cancelled"],
		}

		last_booking = frappe.get_all(
			"Reception Booking",
			filters=filters,
			fields=["queue_number"],
			order_by="queue_number desc",
			limit=1,
		)
		self.queue_number = (last_booking[0].queue_number if last_booking else 0) + 1

	def validate(self):
		self.validate_cancel_permission()
		self.validate_booking_date_permission()
		self.validate_invoiced_edit()
		self.validate_price_only_amendment()
		self.validate_booking_for()
		self.validate_laboratory_scope()
		self.set_patient_details()
		self.validate_services()
		self.set_totals()
		self.validate_payment()

	def validate_laboratory_scope(self):
		if not is_laboratory_restricted():
			return
		allowed_unit = require_laboratory_service_unit()
		if self.appointment_for != "Service Unit" or self.service_unit != allowed_unit:
			frappe.throw(
				_("Laboratory Administrator can access Reception Bookings for {0} only").format(
					frappe.bold(allowed_unit)
				),
				title=_("Not Permitted"),
				exc=frappe.PermissionError,
			)

	def validate_booking_date_permission(self):
		if self.is_new():
			if (
				not _can_change_booking_date()
				and (not self.booking_date or getdate(self.booking_date) < getdate(nowdate()))
			):
				self.booking_date = nowdate()
			return
		stored_booking_date = frappe.db.get_value("Reception Booking", self.name, "booking_date")
		if stored_booking_date and getdate(stored_booking_date) == getdate(self.booking_date):
			# Payment and invoice actions validate an existing booking directly. Its
			# historical date is valid as long as the user has not changed it.
			return
		if (
			not _can_change_booking_date()
			and getdate(self.booking_date) < getdate(nowdate())
		):
			frappe.throw(
				_("Reception employees can select today or a future date only"),
				title=_("Not Permitted"),
				exc=frappe.PermissionError,
			)

	def validate_invoiced_edit(self):
		before = self.get_doc_before_save()
		if not before or not before.invoiced:
			return
		tracked_fields = (
			"company", "appointment_for", "service_unit", "department", "practitioner",
			"booking_date", "booking_time", "patient", "source", "referring_practitioner",
		)
		changed = any(self.has_value_changed(fieldname) for fieldname in tracked_fields)
		changed = changed or _service_signature(self.services) != _service_signature(before.services)
		if changed:
			_check_amend_permission(self)
			frappe.throw(
				_("Use the Amend Booking button first so linked invoices and payments are reversed safely"),
				title=_("Amend Linked Booking"),
			)

	def validate_cancel_permission(self):
		if self.is_new() or self.status != "Cancelled":
			return
		previous_status = frappe.db.get_value("Reception Booking", self.name, "status")
		if previous_status != "Cancelled":
			_check_cancel_permission()

	def set_patient_details(self):
		patient = frappe.db.get_value(
			"Patient", self.patient, ["patient_name", "sex", "customer", "custom_locality", "mobile"], as_dict=True
		)
		if not patient or not patient.customer:
			frappe.throw(_("Patient {0} must be linked to a Customer").format(frappe.bold(self.patient)))
		self.patient_name = patient.patient_name
		self.patient_sex = patient.sex
		self.customer = patient.customer
		self.patient_locality = patient.custom_locality
		self.patient_mobile = patient.mobile
		self.title = _("{0} at {1}").format(patient.patient_name, self.get_booking_target())

	def validate_price_only_amendment(self):
		"""The temporary booking-editor role may change unpaid bookings only."""
		if not self.price_only_amendment:
			return
		if "Reception Service Price Editor" not in frappe.get_roles():
			frappe.throw(_("The price-only amendment session is no longer permitted"))
		if flt(self.paid_amount) > 0.005 or flt(self.amendment_original_paid_amount) > 0.005:
			frappe.throw(
				_("A paid or partly paid Reception Booking cannot be changed with the service-price role"),
				title=_("Paid Booking Cannot Be Amended"),
				exc=frappe.PermissionError,
			)

	def validate_booking_for(self):
		if not self.practitioner:
			frappe.throw(_("Healthcare Practitioner is required for every Reception Booking"))

		required_field = {
			"Service Unit": "service_unit",
			"Department": "department",
			"Practitioner": "practitioner",
		}.get(self.appointment_for)
		if not required_field or not self.get(required_field):
			frappe.throw(_("Select {0} for this booking").format(self.appointment_for or _("booking target")))

		# Practitioner can also be recorded as the responsible doctor when the
		# booking target is a Service Unit or Department.
		for fieldname in {"service_unit", "department"} - {required_field}:
			self.set(fieldname, None)

		if self.service_unit and self.practitioner:
			is_linked = frappe.db.exists(
				"Practitioner Service Unit Schedule",
				{
					"parent": self.practitioner,
					"parenttype": "Healthcare Practitioner",
					"parentfield": "practitioner_schedules",
					"service_unit": self.service_unit,
				},
			)
			if not is_linked:
				frappe.throw(
					_("Healthcare Practitioner {0} is not assigned to Service Unit {1}").format(
						frappe.bold(self.practitioner), frappe.bold(self.service_unit)
					)
				)

	def get_booking_target(self):
		return self.service_unit or self.department or self.practitioner

	def validate_services(self):
		if not self.services:
			frappe.throw(_("Add at least one service"))

		before = self.get_doc_before_save()
		if before:
			previous_rows = {row.name: row for row in before.services}
		elif not self.is_new():
			# Direct actions such as Create Sales Invoice call validate() without a
			# preceding save, so get_doc_before_save() is empty. Compare against the
			# persisted child rows to avoid treating an unchanged legacy rate as an edit.
			previous_rows = {
				row.name: row
				for row in frappe.get_all(
					"Reception Booking Service",
					filters={"parent": self.name},
					fields=["name", "appointment_type", "rate", "discount_amount"],
				)
			}
		else:
			previous_rows = {}
		can_edit_rate = _can_edit_service_rate()
		can_edit_discount = _can_edit_service_discount()
		previous_auto_rate = flt(frappe.db.get_value(
			"Reception Booking", self.name, "staff_discount_percent"
		)) if not self.is_new() else 0
		auto_discount = False
		if not self.invoiced:
			policy = get_discount(self.patient, self.service_unit if self.appointment_for == "Service Unit" else None)
			self.staff_category = policy["category"]
			self.staff_discount_percent = policy["percentage"]
			auto_discount = policy["percentage"] > 0 or previous_auto_rate > 0

		for row in self.services:
			details = get_service_details(
				row.appointment_type,
				self.company,
				self.appointment_for,
				self.service_unit,
				self.department,
				self.practitioner,
			)
			row.service_item = details["service_item"]
			row.duration = details["duration"]
			row.income_account = details["income_account"]
			row.qty = flt(row.qty) or 1
			# Appointment Type supplies the initial rate, but the receptionist may
			# override it on the booking. Never replace an entered rate on save.
			if row.rate is None:
				row.rate = details["rate"]

			previous = previous_rows.get(row.name)
			same_service = previous and previous.appointment_type == row.appointment_type
			allowed_rate = flt(previous.rate) if same_service else flt(details["rate"])
			allowed_discount = flt(previous.discount_amount) if same_service else 0
			if not can_edit_rate and abs(flt(row.rate) - allowed_rate) > 0.000001:
				frappe.throw(
					_("You need the Reception Service Price Editor role to change the service rate in row {0}").format(row.idx),
					title=_("Not Permitted"),
					exc=frappe.PermissionError,
				)
			if auto_discount:
				row.discount_amount = flt(
					flt(row.qty) * flt(row.rate) * flt(self.staff_discount_percent) / 100,
					row.precision("discount_amount") or 2,
				)
			if not auto_discount and not can_edit_discount and abs(flt(row.discount_amount) - allowed_discount) > 0.000001:
				frappe.throw(
					_("Only Accounts Manager or System Manager can change the discount in row {0}").format(row.idx),
					title=_("Not Permitted"),
					exc=frappe.PermissionError,
				)

			if row.qty <= 0:
				frappe.throw(_("Quantity must be greater than zero in row {0}").format(row.idx))
			if flt(row.rate) < 0:
				frappe.throw(_("Rate cannot be negative in row {0}").format(row.idx))
			gross_amount = flt(row.qty) * flt(row.rate)
			row.discount_amount = flt(row.discount_amount)
			if row.discount_amount < 0:
				frappe.throw(_("Discount Amount cannot be negative in row {0}").format(row.idx))
			if row.discount_amount > gross_amount:
				frappe.throw(_("Discount Amount cannot exceed the service total in row {0}").format(row.idx))
			_validate_income_account(row.income_account, self.company, row.idx)

	def set_totals(self):
		for row in self.services:
			gross_amount = flt(row.qty) * flt(row.rate)
			row.amount = gross_amount - flt(row.discount_amount)
		self.total = sum(flt(row.amount) for row in self.services)
		self.total_duration = sum(flt(row.duration) * flt(row.qty) for row in self.services)
		if not self.invoiced:
			original_paid_amount = flt(self.amendment_original_paid_amount)
			if original_paid_amount:
				self.amendment_refund_amount = max(original_paid_amount - flt(self.total), 0)
				self.paid_amount = min(original_paid_amount, flt(self.total))
			else:
				self.amendment_refund_amount = 0
			paid_amount = flt(self.paid_amount)
			self.outstanding_amount = max(flt(self.total) - paid_amount, 0)
			if paid_amount <= 0:
				self.status = "Unpaid"
			elif self.outstanding_amount > 0:
				self.status = "Partly Paid"
			else:
				self.status = "Paid"

	def validate_payment(self):
		if flt(self.paid_amount) < 0:
			frappe.throw(_("Paid Amount cannot be negative"))
		if flt(self.paid_amount) > flt(self.total):
			frappe.throw(_("Paid Amount cannot exceed the booking total"))
		if (
			flt(self.paid_amount)
			and not self.invoiced
			and not flt(self.amendment_original_paid_amount)
			and not self.flags.get("maghfira_payment_action")
		):
			frappe.throw(
				_("Use the Make Payment button so every collected amount creates an accounting document"),
				title=_("Payment Must Be Posted"),
			)
		if flt(self.paid_amount) and not self.mode_of_payment:
			frappe.throw(_("Mode of Payment is required when Paid Amount is entered"))
		if flt(self.paid_amount) and not self.cash_account:
			frappe.throw(_("Cash / Bank Account is required when Paid Amount is entered"))
		if self.cash_account:
			_validate_cash_account(self.cash_account, self.company)


def _validate_cash_account(cash_account, company):
	account = frappe.db.get_value(
		"Account", cash_account, ["company", "root_type", "account_type", "is_group"], as_dict=True
	)
	if (
		not account
		or account.company != company
		or account.root_type != "Asset"
		or account.account_type not in {"Cash", "Bank"}
		or account.is_group
	):
		frappe.throw(_("Select a ledger Cash or Bank account for company {0}").format(company))


def _check_cancel_permission():
	allowed_roles = {"Accounts Manager", "System Manager"}
	if not allowed_roles.intersection(frappe.get_roles()):
		frappe.throw(
			_("Only Accounts Manager or System Manager can cancel a Reception Booking"),
			title=_("Not Permitted"),
			exc=frappe.PermissionError,
		)


def _check_amend_permission(booking):
	roles = set(frappe.get_roles())
	if {"Accounts Manager", "System Manager"}.intersection(roles):
		return
	if "Laboratory Administrator" in roles:
		allowed_unit = require_laboratory_service_unit()
		if booking.appointment_for == "Service Unit" and booking.service_unit == allowed_unit:
			if flt(booking.paid_amount) > 0.005:
				frappe.throw(
					_("Laboratory Administrator cannot amend a Reception Booking after any payment has been collected"),
					title=_("Paid Booking Cannot Be Amended"),
					exc=frappe.PermissionError,
				)
			return
	if "Reception Service Price Editor" in roles:
		if flt(booking.paid_amount) > 0.005:
			frappe.throw(
				_("Reception Service Price Editor cannot amend a booking after any payment has been collected"),
				title=_("Paid Booking Cannot Be Amended"),
				exc=frappe.PermissionError,
			)
		return
	frappe.throw(
		_("Only Accounts Manager, System Manager, or the Laboratory Administrator for this laboratory can amend this Reception Booking"),
		title=_("Not Permitted"),
		exc=frappe.PermissionError,
	)


def _can_change_booking_date():
	return bool({"Accounts Manager", "System Manager"}.intersection(frappe.get_roles()))


def _can_edit_service_rate():
	if frappe.session.user == "Administrator":
		return True
	return bool(
		{
			"Accounts Manager", "System Manager", "Laboratory Administrator",
			"Reception Service Price Editor",
		}.intersection(
			frappe.get_roles()
		)
	)


def _can_edit_service_discount():
	if frappe.session.user == "Administrator":
		return True
	return bool({"Accounts Manager", "System Manager"}.intersection(frappe.get_roles()))


def _service_signature(rows):
	return [
		(
			row.appointment_type, row.service_item, flt(row.qty), flt(row.rate),
			flt(row.discount_amount), row.income_account,
		)
		for row in (rows or [])
	]


def _validate_income_account(income_account, company, row_number=None):
	if not income_account:
		frappe.throw(
			_("Set the company Default Income Account in the billing Item used in row {0}").format(
				row_number or 1
			),
			title=_("Missing Income Account"),
		)
	account = frappe.db.get_value(
		"Account", income_account, ["company", "root_type", "is_group"], as_dict=True
	)
	if not account or account.company != company or account.root_type != "Income" or account.is_group:
		frappe.throw(
			_("Income Account {0} must be a ledger income account for company {1}").format(
				frappe.bold(income_account), frappe.bold(company)
			)
		)


@frappe.whitelist()
def get_reception_user_payment_defaults(company: str) -> dict:
	if not company:
		return {}
	required_columns = (
		"custom_default_reception_mode_of_payment",
		"custom_default_reception_cash_account",
	)
	if not all(frappe.db.has_column("User", fieldname) for fieldname in required_columns):
		return {}
	defaults = frappe.db.get_value(
		"User",
		frappe.session.user,
		list(required_columns),
		as_dict=True,
	) or frappe._dict()

	result = {"mode_of_payment": defaults.custom_default_reception_mode_of_payment or ""}
	cash_account = defaults.custom_default_reception_cash_account
	if cash_account:
		account = frappe.db.get_value(
			"Account",
			cash_account,
			["company", "root_type", "account_type", "is_group", "disabled"],
			as_dict=True,
		)
		if (
			account
			and account.company == company
			and account.root_type == "Asset"
			and account.account_type in {"Cash", "Bank"}
			and not account.is_group
			and not account.disabled
		):
			result["cash_account"] = cash_account
	return result


def _require_current_user_cash_account(company: str) -> str:
	defaults = get_reception_user_payment_defaults(company)
	cash_account = defaults.get("cash_account")
	if not cash_account:
		frappe.throw(
			_("حدد حساب الخزنة / البنك الافتراضي للمستخدم {0} قبل تسجيل أي تحصيل").format(
				frappe.bold(frappe.session.user)
			),
			title=_("خزنة المستخدم غير محددة"),
		)
	_validate_cash_account(cash_account, company)
	return cash_account


def _get_main_refund_cash_account(company: str) -> str:
	"""Resolve the company's main treasury used exclusively for patient refunds."""
	account = frappe.db.get_value(
		"Account",
		{
			"company": company,
			"account_number": "1110",
			"root_type": "Asset",
			"account_type": "Cash",
			"is_group": 0,
			"disabled": 0,
		},
		"name",
	)
	if not account:
		matches = frappe.get_all(
			"Account",
			filters={
				"company": company,
				"account_name": ["like", "%الخزنة الرئيسية%"],
				"root_type": "Asset",
				"account_type": "Cash",
				"is_group": 0,
				"disabled": 0,
			},
			pluck="name",
			limit_page_length=2,
		)
		if len(matches) == 1:
			account = matches[0]
	if not account:
		frappe.throw(
			_("Create or enable the main treasury ledger with account number 1110 for company {0}").format(
				frappe.bold(company)
			),
			title=_("Main Treasury Not Found"),
		)
	_validate_cash_account(account, company)
	return account


def _get_refund_cash_account(booking) -> str:
	"""Same booking day uses the collecting till; later days use main treasury."""
	if getdate(booking.booking_date) == getdate(nowdate()):
		if not booking.cash_account:
			frappe.throw(_("The original collection is missing its Cash / Bank Account"))
		_validate_cash_account(booking.cash_account, booking.company)
		return booking.cash_account
	return _get_main_refund_cash_account(booking.company)


@frappe.whitelist()
def get_service_details(
	appointment_type: str,
	company: str,
	appointment_for: str,
	service_unit: str | None = None,
	department: str | None = None,
	practitioner: str | None = None,
) -> dict:
	if not appointment_type or not company or not appointment_for:
		frappe.throw(_("Select Company, booking target, and Service Type first"))
	allowed_for = frappe.db.get_value("Appointment Type", appointment_type, "allow_booking_for")
	if allowed_for != appointment_for:
		frappe.throw(
			_("Service Type {0} is configured for {1}, not {2}").format(
				frappe.bold(appointment_type), allowed_for, appointment_for
			)
		)

	scope_dt = None
	scope_dn = None
	if appointment_for == "Service Unit":
		scope_dt, scope_dn = "Healthcare Service Unit", service_unit
	elif appointment_for == "Department":
		scope_dt, scope_dn = "Medical Department", department
	elif appointment_for == "Practitioner":
		scope_dt = "Medical Department"
		scope_dn = frappe.db.get_value("Healthcare Practitioner", practitioner, "department")
	else:
		frappe.throw(_("Invalid booking target"))

	if not (service_unit or department or practitioner):
		frappe.throw(_("Select the {0} first").format(appointment_for))

	fields = ["op_consulting_charge_item", "op_consulting_charge"]
	details = None
	if scope_dn:
		details = frappe.db.get_value(
			"Appointment Type Service Item",
			{"parent": appointment_type, "dt": scope_dt, "dn": scope_dn},
			fields,
			as_dict=True,
		)
	# A service-unit booking must use a service explicitly configured for that
	# unit. Do not fall back to a generic or differently scoped service.
	if not details and appointment_for != "Service Unit":
		details = frappe.db.get_value(
			"Appointment Type Service Item",
			{"parent": appointment_type, "dt": ["is", "not set"], "dn": ["is", "not set"]},
			fields,
			as_dict=True,
		)

	# Accept an older unambiguous setup where a single row exists but its scope
	# was configured differently. Multiple scoped rows still require an exact match.
	if not details and appointment_for not in {"Practitioner", "Service Unit"}:
		configured_rows = frappe.get_all(
			"Appointment Type Service Item",
			filters={"parent": appointment_type},
			fields=fields,
			limit_page_length=2,
		)
		if len(configured_rows) == 1:
			details = configured_rows[0]

	if (not details or not details.op_consulting_charge_item) and appointment_for == "Practitioner":
		practitioner_details = frappe.db.get_value(
			"Healthcare Practitioner",
			practitioner,
			["op_consulting_charge_item", "op_consulting_charge"],
			as_dict=True,
		)
		if practitioner_details and practitioner_details.op_consulting_charge_item:
			details = practitioner_details

	if not details or not details.op_consulting_charge_item:
		frappe.throw(
			_("No outpatient billing item is configured for Service Type {0} and {1} {2}").format(
				frappe.bold(appointment_type), appointment_for, frappe.bold(service_unit or department or practitioner)
			),
			title=_("Missing Service Item"),
		)

	item_code = details.op_consulting_charge_item
	item = frappe.db.get_value("Item", item_code, ["disabled", "is_sales_item"], as_dict=True)
	if not item or item.disabled or not item.is_sales_item:
		frappe.throw(
			_("Billing Item {0} must be enabled and marked as Allow Sales in Item master").format(
				frappe.bold(item_code)
			),
			title=_("Item Not Allowed for Sales"),
		)
	rate = flt(details.op_consulting_charge)
	if not rate:
		price_list = frappe.db.get_value("Appointment Type", appointment_type, "price_list")
		if price_list:
			rate = flt(
				frappe.db.get_value(
					"Item Price",
					{"item_code": item_code, "price_list": price_list},
					"price_list_rate",
				)
			)
	if not rate:
		frappe.throw(
			_("No outpatient service price is configured for Service Type {0} and {1} {2}").format(
				frappe.bold(appointment_type), appointment_for, frappe.bold(service_unit or department or practitioner)
			),
			title=_("Missing Service Price"),
		)

	income_account = frappe.db.get_value(
		"Item Default", {"parent": item_code, "company": company}, "income_account"
	)
	_validate_income_account(income_account, company)

	return {
		"service_item": item_code,
		"rate": rate,
		"duration": frappe.db.get_value("Appointment Type", appointment_type, "default_duration") or 0,
		"income_account": income_account,
	}


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_service_units_for_reception(doctype, txt, searchfield, start, page_len, filters):
	filters = frappe._dict(filters or {})
	conditions = [
		"unit.is_group = 0",
		"unit.allow_appointments = 1",
		"unit.name like %(txt)s",
	]
	values = {"txt": f"%{txt}%", "start": start, "page_len": page_len}
	if filters.company:
		conditions.append("unit.company = %(company)s")
		values["company"] = filters.company
	if is_laboratory_restricted():
		conditions.append("unit.name = %(laboratory_service_unit)s")
		values["laboratory_service_unit"] = require_laboratory_service_unit()
	return frappe.db.sql(
		f"""
		select unit.name
		from `tabHealthcare Service Unit` unit
		where {' and '.join(conditions)}
		order by unit.name
		limit %(start)s, %(page_len)s
		""",
		values,
	)


@frappe.whitelist()
def get_laboratory_booking_scope():
	if not is_laboratory_restricted():
		return {"restricted": False}
	return {"restricted": True, "service_unit": require_laboratory_service_unit()}


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_appointment_types_for_service_unit(doctype, txt, searchfield, start, page_len, filters):
	service_unit = (filters or {}).get("service_unit")
	if not service_unit:
		return []
	return frappe.db.sql(
		"""
		select distinct appointment_type.name
		from `tabAppointment Type` appointment_type
		inner join `tabAppointment Type Service Item` service
			on service.parent = appointment_type.name
		where appointment_type.allow_booking_for = 'Service Unit'
			and service.dt = 'Healthcare Service Unit'
			and service.dn = %(service_unit)s
			and appointment_type.name like %(txt)s
		order by appointment_type.name
		limit %(start)s, %(page_len)s
		""",
		{
			"service_unit": service_unit,
			"txt": f"%{txt}%",
			"start": start,
			"page_len": page_len,
		},
	)


@frappe.whitelist()
def get_patient_booking_history(patient: str, current_booking: str | None = None) -> list[dict]:
	if not patient or not frappe.has_permission("Reception Booking", "read"):
		return []

	filters = {
		"patient": patient,
		"booking_date": ["between", [add_days(nowdate(), -60), nowdate()]],
	}
	if current_booking:
		filters["name"] = ["!=", current_booking]
	if is_laboratory_restricted():
		filters["service_unit"] = require_laboratory_service_unit()

	bookings = frappe.get_all(
		"Reception Booking",
		filters=filters,
		fields=[
			"name", "booking_date", "booking_time", "service_unit", "department",
			"practitioner_name", "total", "paid_amount", "outstanding_amount", "status",
		],
		order_by="booking_date desc, booking_time desc",
		limit_page_length=100,
	)
	if not bookings:
		return []

	services_by_booking = {booking.name: [] for booking in bookings}
	service_rows = frappe.get_all(
		"Reception Booking Service",
		filters={"parent": ["in", list(services_by_booking)]},
		fields=["parent", "appointment_type"],
		order_by="idx asc",
		limit_page_length=500,
	)
	for row in service_rows:
		services_by_booking[row.parent].append(row.appointment_type)

	for booking in bookings:
		booking.booking = booking.name
		booking.booking_date = getdate(booking.booking_date).strftime("%d-%m-%Y")
		booking.services = "، ".join(services_by_booking.get(booking.name, []))
		booking.pop("name", None)
	return bookings


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_practitioners_for_service_unit(doctype, txt, searchfield, start, page_len, filters):
	service_unit = (filters or {}).get("service_unit")
	if not service_unit:
		return []
	return frappe.db.sql(
		"""
		select distinct practitioner.name, practitioner.practitioner_name
		from `tabHealthcare Practitioner` practitioner
		inner join `tabPractitioner Service Unit Schedule` schedule
			on schedule.parent = practitioner.name
		where schedule.service_unit = %(service_unit)s
			and schedule.parenttype = 'Healthcare Practitioner'
			and schedule.parentfield = 'practitioner_schedules'
			and practitioner.status = 'Active'
			and (
				practitioner.name like %(txt)s
				or practitioner.practitioner_name like %(txt)s
			)
		order by practitioner.practitioner_name, practitioner.name
		limit %(start)s, %(page_len)s
		""",
		{
			"service_unit": service_unit,
			"txt": f"%{txt}%",
			"start": start,
			"page_len": page_len,
		},
	)


@frappe.whitelist()
def create_sales_invoice(
	booking_name: str,
	mode_of_payment: str | None = None,
	cash_account: str | None = None,
	paid_amount: float = 0,
) -> str:
	booking = frappe.get_doc("Reception Booking", booking_name)
	if frappe.flags.get("maghfira_auto_invoice_booking") != booking.name:
		booking.check_permission("write")
	if booking.status == "Cancelled":
		frappe.throw(_("A cancelled Reception Booking cannot be invoiced"))
	retained_paid_amount = flt(booking.paid_amount) if not booking.invoiced else 0
	retained_mode_of_payment = booking.mode_of_payment
	retained_cash_account = booking.cash_account
	retained_payments = _get_retained_payment_snapshot(booking, retained_paid_amount)
	additional_paid_amount = flt(paid_amount)
	if additional_paid_amount:
		# Never trust the account sent by the browser. Every collection must post
		# only to the current receptionist's configured default cash account.
		cash_account = _require_current_user_cash_account(booking.company)
	booking.mode_of_payment = mode_of_payment or retained_mode_of_payment
	booking.cash_account = cash_account or retained_cash_account
	booking.paid_amount = retained_paid_amount + additional_paid_amount
	booking.flags.maghfira_payment_action = True
	booking.run_method("validate")
	if booking.invoiced:
		frappe.throw(_("Reception Booking {0} is already invoiced").format(frappe.bold(booking.name)))

	existing_invoice = frappe.db.get_value(
		"Sales Invoice Item",
		{"reference_dt": "Reception Booking", "reference_dn": booking.name, "docstatus": ["<", 2]},
		"parent",
	)
	if existing_invoice:
		frappe.throw(_("Sales Invoice {0} already exists for this booking").format(frappe.bold(existing_invoice)))

	invoice = frappe.new_doc("Sales Invoice")
	invoice.patient = booking.patient
	invoice.customer = booking.customer
	invoice.company = booking.company
	# New collections must appear on the day money is actually received. During
	# amendment, the retained payment stays on the replacement invoice's original
	# booking date; any new difference is posted separately below on today's date.
	invoice.posting_date = (
		booking.booking_date if retained_paid_amount else nowdate() if additional_paid_amount else booking.booking_date
	) or nowdate()
	invoice.set_posting_time = 1
	invoice.posting_time = booking.booking_time
	invoice.due_date = getdate(booking.booking_date or nowdate())
	invoice.debit_to = get_party_account("Customer", booking.customer, booking.company)
	if booking.referring_practitioner and frappe.get_meta("Sales Invoice").has_field("ref_practitioner"):
		invoice.ref_practitioner = booking.referring_practitioner
	if booking.service_unit and frappe.get_meta("Sales Invoice").has_field("service_unit"):
		invoice.service_unit = booking.service_unit

	for index, service in enumerate(booking.services):
		item = invoice.append("items", {})
		item.item_code = service.service_item
		item.qty = service.qty
		item.price_list_rate = service.rate
		item.discount_amount = flt(service.discount_amount) / flt(service.qty)
		item.discount_percentage = (
			flt(item.discount_amount) / flt(service.rate) * 100 if flt(service.rate) else 0
		)
		item.rate = flt(service.rate) - flt(item.discount_amount)
		item.income_account = service.income_account
		item.description = service.description or service.appointment_type
		if booking.service_unit and frappe.get_meta("Sales Invoice Item").has_field("service_unit"):
			item.service_unit = booking.service_unit
		if booking.department and frappe.get_meta("Sales Invoice Item").has_field("medical_department"):
			item.medical_department = booking.department
		if booking.practitioner and frappe.get_meta("Sales Invoice Item").has_field("practitioner"):
			item.practitioner = booking.practitioner
		if index == 0:
			item.reference_dt = "Reception Booking"
			item.reference_dn = booking.name

	payment_accounts = []
	direct_retained_payments = [
		row for row in retained_payments if row.get("source_type") == "Sales Invoice"
	]
	entry_retained_payments = [
		row for row in retained_payments if row.get("source_type") != "Sales Invoice"
	]
	if retained_paid_amount and not retained_payments:
		if not retained_mode_of_payment or not retained_cash_account:
			frappe.throw(_("The retained payment is missing its Mode of Payment or Cash / Bank Account"))
		direct_retained_payments = [{
			"mode_of_payment": retained_mode_of_payment,
			"cash_account": retained_cash_account,
			"amount": retained_paid_amount,
			"posting_date": booking.booking_date,
		}]
	for retained_payment in direct_retained_payments:
		invoice.is_pos = 1
		payment = invoice.append("payments", {})
		payment.mode_of_payment = retained_payment["mode_of_payment"]
		payment.amount = retained_payment["amount"]
		if frappe.get_meta("Sales Invoice Payment").has_field("account"):
			payment.account = retained_payment["cash_account"]
		payment_accounts.append(retained_payment["cash_account"])
	if additional_paid_amount and not retained_paid_amount:
		invoice.is_pos = 1
		payment = invoice.append("payments", {})
		payment.mode_of_payment = mode_of_payment
		payment.amount = additional_paid_amount
		if frappe.get_meta("Sales Invoice Payment").has_field("account"):
			payment.account = cash_account
		payment_accounts.append(cash_account)

	# Persist in the current transaction so the Sales Invoice before_save hook can
	# restore it after ERPNext applies the Mode of Payment default account.
	frappe.db.set_value(
		"Reception Booking",
		booking.name,
		{"mode_of_payment": booking.mode_of_payment, "cash_account": booking.cash_account},
		update_modified=False,
	)
	invoice.flags.maghfira_payment_accounts = payment_accounts
	invoice.set_missing_values(for_validate=True)
	invoice.flags.ignore_mandatory = True
	invoice.save(ignore_permissions=True)
	if payment_accounts and any(
		index >= len(payment_accounts) or payment.account != payment_accounts[index]
		for index, payment in enumerate(invoice.payments)
	):
		frappe.throw(_("Could not apply the Cash / Bank Accounts selected in Reception Booking"))
	invoice.submit()
	for retained_payment in entry_retained_payments:
		_create_payment_for_invoice(
			booking,
			invoice,
			retained_payment["mode_of_payment"],
			retained_payment["cash_account"],
			retained_payment["amount"],
			posting_date=retained_payment.get("posting_date"),
		)
	if retained_paid_amount and additional_paid_amount:
		_create_payment_for_invoice(
			booking, invoice, mode_of_payment, cash_account, additional_paid_amount
		)
	if booking.amendment_payment_snapshot:
		frappe.db.set_value(
			"Reception Booking",
			booking.name,
			"amendment_payment_snapshot",
			None,
			update_modified=False,
		)
	frappe.msgprint(_("Sales Invoice {0} created").format(invoice.name), alert=True)
	return invoice.name


@frappe.whitelist()
def create_payment_entry(
	booking_name: str,
	mode_of_payment: str,
	cash_account: str,
	paid_amount: float,
) -> str:
	booking = frappe.get_doc("Reception Booking", booking_name)
	booking.check_permission("write")
	if booking.status == "Cancelled":
		frappe.throw(_("A cancelled Reception Booking cannot receive payments"))
	if not booking.invoiced or not booking.ref_sales_invoice:
		frappe.throw(_("Create the Sales Invoice before recording an additional payment"))

	invoice = frappe.get_doc("Sales Invoice", booking.ref_sales_invoice)
	if invoice.docstatus != 1:
		frappe.throw(_("Sales Invoice {0} is not submitted").format(frappe.bold(invoice.name)))
	amount = flt(paid_amount)
	outstanding = flt(invoice.outstanding_amount)
	if amount <= 0:
		frappe.throw(_("Paid Amount must be greater than zero"))
	if amount > outstanding:
		frappe.throw(_("Paid Amount cannot exceed the outstanding amount {0}").format(outstanding))
	if not mode_of_payment:
		frappe.throw(_("Mode of Payment is required"))
	cash_account = _require_current_user_cash_account(booking.company)

	payment_entry = _create_payment_for_invoice(
		booking, invoice, mode_of_payment, cash_account, amount
	)
	frappe.msgprint(_("Payment Entry {0} created").format(payment_entry.name), alert=True)
	return payment_entry.name


@frappe.whitelist()
def refund_booking_payment(booking_name: str, amount: float, reason: str) -> str:
	"""Refund collected money while keeping the booked service and its debt open."""
	_check_cancel_permission()
	booking = frappe.get_doc("Reception Booking", booking_name)
	booking.check_permission("write")
	if booking.status == "Cancelled":
		frappe.throw(_("A cancelled Reception Booking cannot receive another payment refund"))
	if not booking.invoiced or not booking.ref_sales_invoice:
		frappe.throw(_("This Reception Booking does not have a submitted Sales Invoice"))
	amount = flt(amount)
	reason = (reason or "").strip()
	if amount <= 0:
		frappe.throw(_("Return Amount must be greater than zero"))
	if not reason:
		frappe.throw(_("Return Reason is required"))
	refundable = flt(booking.paid_amount)
	if amount > refundable + 0.005:
		frappe.throw(
			_("Return Amount cannot exceed the currently collected amount {0}").format(
				frappe.format_value(refundable, {"fieldtype": "Currency"})
			)
		)

	invoice = frappe.get_doc("Sales Invoice", booking.ref_sales_invoice)
	if invoice.docstatus != 1:
		frappe.throw(_("Sales Invoice {0} is not submitted").format(invoice.name))
	refund_cash_account = _get_refund_cash_account(booking)

	receivable_account = invoice.debit_to or get_party_account(
		"Customer", booking.customer, booking.company
	)
	journal = frappe.new_doc("Journal Entry")
	journal.company = booking.company
	journal.posting_date = nowdate()
	journal.voucher_type = "Journal Entry"
	journal.user_remark = "[Reception Booking Refund: {0}] {1}".format(booking.name, reason)
	receivable = journal.append("accounts", {})
	receivable.account = receivable_account
	receivable.party_type = "Customer"
	receivable.party = booking.customer
	receivable.debit_in_account_currency = amount
	receivable.reference_type = "Sales Invoice"
	receivable.reference_name = invoice.name
	receivable.user_remark = reason
	cash = journal.append("accounts", {})
	cash.account = refund_cash_account
	cash.credit_in_account_currency = amount
	cash.user_remark = reason
	journal.flags.ignore_mandatory = True
	journal.save(ignore_permissions=True)
	journal.submit()

	new_paid = max(refundable - amount, 0)
	new_outstanding = max(flt(booking.total) - new_paid, 0)
	frappe.db.set_value(
		"Reception Booking",
		booking.name,
		{
			"paid_amount": new_paid,
			"outstanding_amount": new_outstanding,
			"status": "Unpaid" if new_paid <= 0.005 else "Partly Paid",
		},
		update_modified=False,
	)
	frappe.msgprint(
		_("Payment refund {0} was posted on {1}").format(
			frappe.bold(journal.name), frappe.bold(nowdate())
		),
		alert=True,
	)
	return journal.name


def _create_payment_for_invoice(
	booking, invoice, mode_of_payment, cash_account, amount, posting_date=None
):
	payment_entry = get_payment_entry(
		"Sales Invoice",
		invoice.name,
		party_amount=amount,
		bank_account=cash_account,
	)
	payment_entry.mode_of_payment = mode_of_payment
	if posting_date:
		payment_entry.posting_date = getdate(posting_date)
	payment_entry.paid_to = cash_account
	payment_entry.paid_amount = amount
	payment_entry.received_amount = amount
	for reference in payment_entry.references:
		if reference.reference_doctype == "Sales Invoice" and reference.reference_name == invoice.name:
			reference.allocated_amount = amount

	payment_entry.save(ignore_permissions=True)
	payment_entry.submit()
	frappe.db.set_value(
		"Reception Booking",
		booking.name,
		{"mode_of_payment": mode_of_payment, "cash_account": cash_account},
		update_modified=False,
	)
	return payment_entry


def _get_invoice_payment_snapshot(invoice):
	"""Capture every collection separately before cancelling an invoice for amendment."""
	payments = []
	for payment in invoice.payments or []:
		amount = flt(payment.amount)
		if amount <= 0.005:
			continue
		payments.append({
			"source_type": "Sales Invoice",
			"posting_date": str(invoice.posting_date),
			"mode_of_payment": payment.mode_of_payment,
			"cash_account": payment.account,
			"amount": amount,
		})

	references = frappe.get_all(
		"Payment Entry Reference",
		filters={
			"reference_doctype": "Sales Invoice",
			"reference_name": invoice.name,
			"docstatus": 1,
		},
		fields=["parent", "allocated_amount", "idx"],
		order_by="parent, idx",
	)
	for reference in references:
		amount = flt(reference.allocated_amount)
		if amount <= 0.005:
			continue
		payment_entry = frappe.db.get_value(
			"Payment Entry",
			reference.parent,
			["posting_date", "mode_of_payment", "paid_to", "docstatus"],
			as_dict=True,
		)
		if not payment_entry or payment_entry.docstatus != 1:
			continue
		payments.append({
			"source_type": "Payment Entry",
			"posting_date": str(payment_entry.posting_date),
			"mode_of_payment": payment_entry.mode_of_payment,
			"cash_account": payment_entry.paid_to,
			"amount": amount,
		})
	return payments


def _get_retained_payment_snapshot(booking, retained_paid_amount):
	if retained_paid_amount <= 0.005 or not booking.amendment_payment_snapshot:
		return []
	try:
		payments = json.loads(booking.amendment_payment_snapshot)
	except (TypeError, ValueError):
		frappe.throw(_("The saved payment details for this amendment are invalid"))
	if not isinstance(payments, list):
		frappe.throw(_("The saved payment details for this amendment are invalid"))

	remaining = retained_paid_amount
	result = []
	for row in payments:
		if remaining <= 0.005:
			break
		amount = min(flt(row.get("amount")), remaining)
		if amount <= 0.005:
			continue
		mode_of_payment = row.get("mode_of_payment")
		cash_account = row.get("cash_account")
		if not mode_of_payment or not cash_account:
			frappe.throw(_("A retained payment is missing its Mode of Payment or Cash / Bank Account"))
		_validate_cash_account(cash_account, booking.company)
		result.append({
			"source_type": row.get("source_type") or "Payment Entry",
			"posting_date": row.get("posting_date") or booking.booking_date,
			"mode_of_payment": mode_of_payment,
			"cash_account": cash_account,
			"amount": amount,
		})
		remaining -= amount
	if remaining > 0.005:
		frappe.throw(_("The saved payment details do not equal the retained paid amount"))
	return result


@frappe.whitelist()
def get_booking_payment_history(booking_name: str) -> list[dict]:
	booking = frappe.get_doc("Reception Booking", booking_name)
	booking.check_permission("read")
	if not booking.ref_sales_invoice:
		return []

	invoice = frappe.db.get_value(
		"Sales Invoice",
		booking.ref_sales_invoice,
		["name", "posting_date", "docstatus"],
		as_dict=True,
	)
	if not invoice or invoice.docstatus != 1:
		return []

	rows = []
	for payment in frappe.get_all(
		"Sales Invoice Payment",
		filters={"parent": invoice.name, "parenttype": "Sales Invoice", "docstatus": 1},
		fields=["mode_of_payment", "amount", "account", "idx"],
		order_by="idx",
	):
		if flt(payment.amount):
			rows.append(
				{
					"posting_date": invoice.posting_date,
					"voucher_type": "Sales Invoice",
					"voucher_no": invoice.name,
					"mode_of_payment": payment.mode_of_payment,
					"cash_account": payment.account,
					"amount": flt(payment.amount),
				}
			)

	references = frappe.get_all(
		"Payment Entry Reference",
		filters={
			"reference_doctype": "Sales Invoice",
			"reference_name": invoice.name,
			"docstatus": 1,
		},
		fields=["parent", "allocated_amount"],
	)
	payment_names = list({row.parent for row in references})
	payment_entries = {}
	if payment_names:
		payment_entries = {
			row.name: row
			for row in frappe.get_all(
				"Payment Entry",
				filters={"name": ["in", payment_names], "docstatus": 1},
				fields=["name", "posting_date", "mode_of_payment", "paid_to"],
			)
		}
	for reference in references:
		payment_entry = payment_entries.get(reference.parent)
		if payment_entry and flt(reference.allocated_amount):
			rows.append(
				{
					"posting_date": payment_entry.posting_date,
					"voucher_type": "Payment Entry",
					"voucher_no": payment_entry.name,
					"mode_of_payment": payment_entry.mode_of_payment,
					"cash_account": payment_entry.paid_to,
					"amount": flt(reference.allocated_amount),
				}
			)

	refund_prefix = f"[Reception Booking Refund: {booking.name}]%"
	for refund in frappe.get_all(
		"Journal Entry",
		filters={"docstatus": 1, "user_remark": ["like", refund_prefix]},
		fields=["name", "posting_date", "user_remark"],
	):
		cash_row = next(
			(
				row for row in frappe.get_all(
					"Journal Entry Account",
					filters={"parent": refund.name, "credit_in_account_currency": [">", 0]},
					fields=["credit_in_account_currency", "account"],
				)
				if frappe.db.get_value("Account", row.account, "account_type") in {"Cash", "Bank"}
			),
			None,
		)
		if cash_row:
			rows.append(
				{
					"posting_date": refund.posting_date,
					"voucher_type": "Journal Entry",
					"voucher_no": refund.name,
					"mode_of_payment": _("Refund"),
					"cash_account": cash_row.account,
					"amount": -flt(cash_row.credit_in_account_currency),
				}
			)
	return sorted(rows, key=lambda row: (getdate(row["posting_date"]), row["voucher_no"]))


@frappe.whitelist()
def cancel_booking(booking_name: str, cancellation_reason: str | None = None) -> None:
	_check_cancel_permission()
	booking = frappe.get_doc("Reception Booking", booking_name)
	if booking.status == "Cancelled":
		return
	cancellation_reason = (cancellation_reason or "").strip()
	if not cancellation_reason:
		frappe.throw(_("Cancellation Reason is required"))

	invoice = None
	if booking.ref_sales_invoice and frappe.db.exists("Sales Invoice", booking.ref_sales_invoice):
		invoice = frappe.get_doc("Sales Invoice", booking.ref_sales_invoice)

	paid_before_cancel = _get_invoice_collected_amount(invoice)
	return_invoice = None
	if (
		invoice
		and paid_before_cancel > 0.005
		and getdate(booking.booking_date) != getdate(nowdate())
	):
		return_invoice = _create_later_day_booking_return(
			booking, invoice, paid_before_cancel, cancellation_reason
		)
	else:
		# Returning a same-day collection cancels its source documents, leaving
		# today's ledger exactly as though the collection never happened.
		_cancel_invoice_and_payments(invoice)

	frappe.db.set_value(
		"Reception Booking",
		booking.name,
		{
			"status": "Cancelled",
			"invoiced": 0,
			"paid_amount": 0,
			"outstanding_amount": 0,
			"ref_sales_invoice": invoice.name if invoice else None,
			"cancelled_paid_amount": paid_before_cancel,
			"cancelled_at": now(),
			"cancelled_by": frappe.session.user,
			"cancellation_reason": cancellation_reason,
		},
		update_modified=False,
	)
	message = _("Reception Booking {0} cancelled").format(booking.name)
	if return_invoice:
		message += _(". Return Sales Invoice {0} was posted on {1}").format(
			frappe.bold(return_invoice.name), frappe.bold(nowdate())
		)
	frappe.msgprint(message, alert=True)


def _all_collections_are_today(invoice) -> bool:
	"""Return true only when every submitted collection is on today's ledger date."""
	if not invoice:
		return True
	collection_dates = []
	if any(flt(row.amount) for row in (invoice.payments or [])):
		collection_dates.append(getdate(invoice.posting_date))
	references = frappe.get_all(
		"Payment Entry Reference",
		filters={
			"reference_doctype": "Sales Invoice",
			"reference_name": invoice.name,
			"docstatus": 1,
		},
		pluck="parent",
	)
	if references:
		collection_dates.extend(
			getdate(row.posting_date)
			for row in frappe.get_all(
				"Payment Entry",
				filters={"name": ["in", list(set(references))], "docstatus": 1},
				fields=["posting_date"],
			)
		)
	return bool(collection_dates) and all(date == getdate(nowdate()) for date in collection_dates)


def _create_later_day_booking_return(booking, invoice, paid_amount, reason):
	"""Reverse the service and refund collected cash today without rewriting history."""
	return_invoice = make_return_doc("Sales Invoice", invoice.name)
	return_invoice.posting_date = nowdate()
	return_invoice.set_posting_time = 1
	return_invoice.posting_time = frappe.utils.nowtime()
	return_invoice.remarks = _("Return for Reception Booking {0}: {1}").format(
		booking.name, reason
	)
	# The mapper copies the booking reference from the original item. Clear it on
	# the credit note: the return is linked through return_against, otherwise
	# Healthcare rejects it as a second invoice for the same booking.
	for item in return_invoice.items:
		item.reference_dt = None
		item.reference_dn = None
	if paid_amount > 0.005:
		if not booking.mode_of_payment:
			frappe.throw(
				_("The original collection is missing its Mode of Payment")
			)
		refund_cash_account = _get_refund_cash_account(booking)
		return_invoice.is_pos = 1
		return_invoice.set("payments", [])
		payment = return_invoice.append("payments", {})
		payment.mode_of_payment = booking.mode_of_payment
		payment.amount = -abs(flt(paid_amount))
		if frappe.get_meta("Sales Invoice Payment").has_field("account"):
			payment.account = refund_cash_account
		return_invoice.flags.maghfira_payment_accounts = [refund_cash_account]

	return_invoice.flags.ignore_mandatory = True
	return_invoice.save(ignore_permissions=True)
	return_invoice.submit()
	return return_invoice


@frappe.whitelist()
def reopen_booking_for_amendment(booking_name: str) -> None:
	booking = frappe.get_doc("Reception Booking", booking_name)
	_check_amend_permission(booking)
	if booking.status == "Cancelled":
		frappe.throw(_("A cancelled Reception Booking cannot be amended"))
	if not booking.invoiced or not booking.ref_sales_invoice:
		return

	invoice = frappe.get_doc("Sales Invoice", booking.ref_sales_invoice)
	payment_snapshot = _get_invoice_payment_snapshot(invoice)
	paid_before_cancel = sum(flt(row["amount"]) for row in payment_snapshot)
	_cancel_invoice_and_payments(invoice)
	limited_editor_amendment = int(
		"Reception Service Price Editor" in frappe.get_roles()
		and not {"Accounts Manager", "System Manager", "Laboratory Administrator"}.intersection(
			frappe.get_roles()
		)
	)
	frappe.db.set_value(
		"Reception Booking",
		booking.name,
		{
			"status": (
				"Unpaid" if paid_before_cancel <= 0
				else "Paid" if paid_before_cancel >= flt(booking.total)
				else "Partly Paid"
			),
			"invoiced": 0,
			"paid_amount": paid_before_cancel,
			"amendment_original_paid_amount": paid_before_cancel,
			"amendment_payment_snapshot": frappe.as_json(payment_snapshot),
			"amendment_refund_amount": 0,
			"outstanding_amount": max(flt(booking.total) - paid_before_cancel, 0),
			"ref_sales_invoice": None,
			"price_only_amendment": limited_editor_amendment,
		},
		update_modified=False,
	)
	frappe.msgprint(
		_("Booking opened for amendment. The collected amount {0} will be retained on the replacement invoice.").format(
			frappe.format_value(paid_before_cancel, {"fieldtype": "Currency"})
		),
		alert=True,
	)


def _get_invoice_collected_amount(invoice):
	if not invoice or invoice.docstatus != 1:
		return 0
	return max(0, flt(abs(invoice.grand_total) - abs(invoice.outstanding_amount)))


def _cancel_invoice_and_payments(invoice):
	if not invoice or invoice.docstatus != 1:
		return
	payment_entries = frappe.get_all(
		"Payment Entry Reference",
		filters={
			"reference_doctype": "Sales Invoice",
			"reference_name": invoice.name,
			"docstatus": 1,
		},
		pluck="parent",
	)
	for payment_entry_name in set(payment_entries):
		payment_entry = frappe.get_doc("Payment Entry", payment_entry_name)
		other_allocations = [
			row
			for row in payment_entry.references
			if flt(row.allocated_amount)
			and not (
				row.reference_doctype == "Sales Invoice" and row.reference_name == invoice.name
			)
		]
		if other_allocations:
			frappe.throw(
				_("Payment Entry {0} also pays other documents and cannot be cancelled automatically").format(
					frappe.bold(payment_entry.name)
				)
			)
		payment_entry.flags.ignore_permissions = True
		payment_entry.cancel()

	# Cancelling Payment Entries updates the invoice timestamp and outstanding.
	invoice.reload()
	invoice.flags.ignore_permissions = True
	invoice.cancel()
