"""Prevent duplicate patient mobile numbers, including formatting variants."""

import unicodedata

import frappe


def normalize_mobile(value):
	text = str(value or "").strip()
	if not text:
		return ""
	characters = []
	for character in text:
		if character.isdecimal():
			characters.append(str(unicodedata.decimal(character)))
		elif character not in "+-()." and not character.isspace():
			# Do not silently reinterpret extensions or malformed phone numbers.
			return text.casefold()
	digits = "".join(characters)
	if digits.startswith("0020"):
		digits = digits[2:]
	if digits.startswith("20") and len(digits) == 12 and digits[2:4] in {"10", "11", "12", "15"}:
		digits = "0" + digits[2:]
	return digits or text


def validate_unique_mobile(doc, method=None):
	key = normalize_mobile(doc.get("mobile"))
	if not key:
		return
	# Hold this database row lock until the save transaction ends. Concurrent
	# patient creates must not both pass the duplicate check before inserting.
	frappe.db.sql("select name from `tabDocType` where name = 'Patient' for update")
	# A locking/current read also sees records committed while waiting for the
	# lock under MariaDB's repeatable-read isolation. Compare legacy formatting
	# without modifying existing patient/contact data.
	patients = frappe.db.sql(
		"""select name, mobile from `tabPatient`
		where ifnull(mobile, '') != '' and name != %s for update""",
		(doc.name or "",),
		as_dict=True,
	)
	if any(normalize_mobile(patient.mobile) == key for patient in patients):
		frappe.throw(
			"رقم الموبايل مسجّل بالفعل لمريض آخر. استخدم ملف المريض الموجود أو أدخل رقمًا مختلفًا.",
			title="رقم موبايل مكرر",
		)
