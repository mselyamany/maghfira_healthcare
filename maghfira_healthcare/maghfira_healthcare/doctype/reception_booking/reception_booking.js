frappe.ui.form.on("Reception Booking", {
	setup(frm) {
		frm.set_query("service_unit", () => ({
			query: "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.get_service_units_for_reception",
			filters: { company: frm.doc.company },
		}));
		frm.set_query("practitioner", () => {
			if (frm.doc.service_unit) {
				return {
					query: "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.get_practitioners_for_service_unit",
					filters: { service_unit: frm.doc.service_unit },
				};
			}
			if (frm.doc.department) {
				return { filters: { department: frm.doc.department, status: "Active" } };
			}
			return { filters: { status: "Active" } };
		});
		frm.set_query("appointment_type", "services", () => {
			if (frm.doc.appointment_for === "Service Unit" && frm.doc.service_unit) {
				return {
					query: "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.get_appointment_types_for_service_unit",
					filters: { service_unit: frm.doc.service_unit },
				};
			}
			return { filters: { allow_booking_for: frm.doc.appointment_for } };
		});
		frm.set_query("cash_account", () => ({
			filters: {
				company: frm.doc.company,
				root_type: "Asset",
				account_type: ["in", ["Cash", "Bank"]],
				is_group: 0,
				disabled: 0,
			},
		}));
	},

	async onload(frm) {
		if (frm.is_new()) {
			// Ignore any date inherited from list filters when starting a booking.
			await frm.set_value("booking_date", frappe.datetime.get_today());
		}
		if (frm.is_new() && !frm.doc.company) {
			await frm.set_value("company", frappe.defaults.get_user_default("Company"));
		}
		await apply_laboratory_booking_scope(frm);
		await apply_user_payment_defaults(frm);
		if (!frm.doc.invoiced) await refresh_staff_discount(frm);
		schedule_patient_booking_history(frm);
	},

	onload_post_render(frm) {
		schedule_patient_booking_history(frm);
	},

	after_save(frm) {
		// Automatic invoice creation happens in the same request. Always keep Desk
		// on the newly saved Reception Booking instead of following a stale route.
		if (frm.doc.name) {
			frappe.set_route("Form", "Reception Booking", frm.doc.name);
		}
	},

	refresh(frm) {
		schedule_patient_booking_history(frm);
		render_booking_payment_history(frm);
		apply_service_financial_permissions(frm);
		if (frm.__laboratory_restricted) {
			frm.set_df_property("appointment_for", "read_only", 1);
			frm.set_df_property("service_unit", "read_only", 1);
		}
		const cancelled = frm.doc.status === "Cancelled";
		const paid = frm.doc.status === "Paid" && Boolean(frm.doc.invoiced);
		const locked = Boolean(frm.doc.invoiced) || cancelled;
		if (paid) {
			frm.disable_save();
			frm.page.clear_primary_action();
		} else if (!cancelled) {
			frm.enable_save();
		}
		[
			"company",
			"appointment_for",
			"service_unit",
			"department",
			"practitioner",
			"booking_date",
			"booking_time",
			"patient",
			"source",
			"referring_practitioner",
			"services",
			"mode_of_payment",
			"cash_account",
		].forEach(fieldname => frm.set_df_property(fieldname, "read_only", locked));
		frm.set_df_property("paid_amount", "read_only", 1);
		frm.set_df_property("booking_date", "read_only", locked);

		if (!paid && !cancelled && (frm.is_new() || frm.is_dirty())) {
			frm.page.set_primary_action(__("Book"), () => frm.save());
		}

		if (!frm.is_new() && !locked && flt(frm.doc.outstanding_amount) > 0) {
			frm.add_custom_button(__("Make Payment"), () => show_payment_dialog(frm));
		}
		if (!frm.is_new() && !cancelled && frm.doc.invoiced && flt(frm.doc.outstanding_amount) > 0) {
			frm.add_custom_button(__("Make Payment"), () => show_payment_dialog(frm));
		}

		if (frm.doc.ref_sales_invoice) {
			frm.add_custom_button(__("Sales Invoice"), () => {
				frappe.set_route("Form", "Sales Invoice", frm.doc.ref_sales_invoice);
			}, __("View"));
		}

		const can_cancel = ["Accounts Manager", "System Manager"].some(role =>
			(frappe.user_roles || []).includes(role)
		);
		const can_amend = can_cancel || (
			(frappe.user_roles || []).includes("Laboratory Administrator")
			&& flt(frm.doc.paid_amount) <= 0.005
		) || (
			(frappe.user_roles || []).includes("Reception Service Price Editor")
			&& flt(frm.doc.paid_amount) <= 0.005
		);
		if (!frm.is_new() && !cancelled && can_cancel) {
			frm.add_custom_button(__("Cancel"), () => cancel_booking(frm));
		}
		if (!frm.is_new() && !cancelled && frm.doc.invoiced && can_amend) {
			frm.add_custom_button("تعديل الحجز", () => amend_booking(frm));
		}
	},

	company(frm) {
		frm.set_value("service_unit", null);
		frm.set_value("department", null);
		frm.set_value("practitioner", null);
		frm.set_value("cash_account", null);
		clear_service_details(frm);
		apply_user_payment_defaults(frm);
		if (frm.__laboratory_restricted) apply_laboratory_booking_scope(frm);
	},

	appointment_for(frm) {
		frm.set_value("service_unit", null);
		frm.set_value("department", null);
		frm.set_value("practitioner", null);
		frm.clear_table("services");
		frm.refresh_field("services");
		calculate_totals(frm);
	},

	patient(frm) {
		schedule_patient_booking_history(frm);
		return refresh_staff_discount(frm);
	},

	service_unit(frm) {
		frm.set_value("practitioner", null);
		refresh_staff_discount(frm);
		refresh_all_service_details(frm);
	},

	department(frm) {
		frm.set_value("practitioner", null);
		refresh_all_service_details(frm);
	},

	practitioner(frm) {
		refresh_all_service_details(frm);
	},

	paid_amount(frm) {
		calculate_totals(frm);
	},

	booking_date(frm) {
		const can_backdate = ["Accounts Manager", "System Manager"].some(role =>
			(frappe.user_roles || []).includes(role)
		);
		if (
			!can_backdate
			&& frm.doc.booking_date
			&& frappe.datetime.get_diff(frm.doc.booking_date, frappe.datetime.get_today()) < 0
		) {
			frappe.msgprint("موظف الاستقبال يمكنه اختيار تاريخ اليوم أو تاريخ قادم فقط.");
			frm.set_value("booking_date", frappe.datetime.get_today());
		}
	},
});

async function apply_laboratory_booking_scope(frm) {
	const response = await frappe.call({
		method: "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.get_laboratory_booking_scope",
		freeze: false,
	});
	const scope = response.message || {};
	frm.__laboratory_restricted = Boolean(scope.restricted);
	if (!scope.restricted) return;
	if (frm.doc.appointment_for !== "Service Unit") {
		await frm.set_value("appointment_for", "Service Unit");
	}
	if (frm.doc.service_unit !== scope.service_unit) {
		await frm.set_value("service_unit", scope.service_unit);
	}
	frm.set_df_property("appointment_for", "read_only", 1);
	frm.set_df_property("service_unit", "read_only", 1);
}

function apply_service_financial_permissions(frm) {
	const roles = frappe.user_roles || [];
	const can_edit_rate = [
		"Accounts Manager", "System Manager", "Laboratory Administrator",
		"Reception Service Price Editor",
	]
		.some(role => roles.includes(role));
	const can_edit_discount = ["Accounts Manager", "System Manager"]
		.some(role => roles.includes(role));
	const grid = frm.get_field("services") && frm.get_field("services").grid;
	if (!grid) return;
	grid.update_docfield_property("rate", "read_only", can_edit_rate ? 0 : 1);
	grid.update_docfield_property("discount_amount", "read_only", can_edit_discount && !flt(frm.doc.staff_discount_percent) ? 0 : 1);
	grid.refresh();
}

function amend_booking(frm) {
	frappe.confirm(
		"سيتم فتح الحجز للتعديل مع الاحتفاظ بالمبلغ المدفوع لإضافته تلقائيًا إلى الفاتورة المعدلة. هل تريد المتابعة؟",
		() => frappe.call({
			method: "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.reopen_booking_for_amendment",
			args: { booking_name: frm.doc.name },
			freeze: true,
			freeze_message: "جاري فتح الحجز للتعديل مع حفظ قيمة المدفوع...",
		}).then(() => frm.reload_doc()),
	);
}

function render_booking_payment_history(frm) {
	const field = frm.get_field("payment_history_html");
	if (!field) return;
	if (frm.is_new()) {
		field.$wrapper.html('<div class="text-muted">يظهر سجل الدفع بعد حفظ الحجز وإنشاء الفاتورة.</div>');
		return;
	}
	frappe.call({
		method: "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.get_booking_payment_history",
		args: { booking_name: frm.doc.name },
	}).then(r => {
		const rows = r.message || [];
		if (!rows.length) {
			field.$wrapper.html('<div class="text-muted">لا توجد دفعات مسجلة على هذا الحجز.</div>');
			return;
		}
		const escape = value => frappe.utils.escape_html(String(value || ""));
		const body = rows.map((row, index) => {
			const route = `/app/${frappe.router.slug(row.voucher_type)}/${encodeURIComponent(row.voucher_no)}`;
			return `<tr>
				<td>${index + 1}</td>
				<td>${escape(frappe.datetime.str_to_user(row.posting_date))}</td>
				<td><a href="${route}">${escape(row.voucher_no)}</a></td>
				<td>${escape(row.mode_of_payment)}</td>
				<td>${escape(row.cash_account)}</td>
				<td class="text-end">${format_currency(row.amount, null, 2)}</td>
			</tr>`;
		}).join("");
		field.$wrapper.html(`<div class="table-responsive" dir="rtl">
			<table class="table table-bordered table-hover">
				<thead><tr><th>م</th><th>التاريخ</th><th>رقم المستند</th><th>طريقة السداد</th><th>حساب الخزنة</th><th>المبلغ</th></tr></thead>
				<tbody>${body}</tbody>
			</table>
		</div>`);
	});
}

function apply_user_payment_defaults(frm) {
	if (!frm.is_new() || !frm.doc.company) return Promise.resolve();
	return frappe.call({
		method: "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.get_reception_user_payment_defaults",
		args: { company: frm.doc.company },
		freeze: false,
	}).then(r => {
		const defaults = r.message || {};
		const updates = [];
		if (!frm.doc.mode_of_payment && defaults.mode_of_payment) {
			updates.push(frm.set_value("mode_of_payment", defaults.mode_of_payment));
		}
		if (!frm.doc.cash_account && defaults.cash_account) {
			updates.push(frm.set_value("cash_account", defaults.cash_account));
		}
		return Promise.all(updates);
	});
}

function schedule_patient_booking_history(frm) {
	if (frm.__patient_history_timer) {
		clearTimeout(frm.__patient_history_timer);
	}
	frm.__patient_history_timer = setTimeout(() => {
		frm.__patient_history_timer = null;
		render_patient_booking_history(frm);
	}, 250);
}

function render_patient_booking_history(frm) {
	const history = get_patient_history_wrapper(frm);
	if (!history) return;
	history.section.toggle(Boolean(frm.doc.patient));
	if (!frm.doc.patient) {
		set_patient_history_collapsed(history, true);
		history.section.removeAttr("data-maghfira-history-patient");
		history.body.empty();
		return;
	}

	const requested_patient = frm.doc.patient;
	const previous_patient = history.section.attr("data-maghfira-history-patient");
	if (previous_patient !== requested_patient) {
		history.section.attr("data-maghfira-history-patient", requested_patient);
		history.body.empty();
		set_patient_history_collapsed(history, true);
	}
	configure_patient_history_toggle(frm, history);
	if (history.section.attr("data-maghfira-history-expanded") !== "1") return;

	history.body.html(`<div class="text-muted small">${__("Loading previous bookings...")}</div>`);
	frappe.call({
		method: "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.get_patient_booking_history",
		args: {
			patient: requested_patient,
			current_booking: frm.is_new() ? null : frm.doc.name,
		},
		freeze: false,
	}).then(r => {
		if (frm.doc.patient !== requested_patient) return;
		const rows = r.message || [];
		if (!rows.length) {
			history.body.html(`<div class="text-muted small">${__("No bookings during the last 60 days")}</div>`);
			return;
		}

		const escape = value => String(value || "").replace(/[&<>"']/g, character => ({
			"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;",
		})[character]);
		const body = rows.map(row => `
			<tr>
				<td>${escape(row.booking_date)}</td>
				<td>${escape(row.booking)}</td>
				<td>${escape(row.service_unit || row.department || "")}</td>
				<td>${escape(row.practitioner_name || "")}</td>
				<td>${escape(row.services)}</td>
				<td>${format_currency(row.total, null, 2)}</td>
				<td>${format_currency(row.paid_amount, null, 2)}</td>
				<td>${format_currency(row.outstanding_amount, null, 2)}</td>
				<td>${escape(__(row.status))}</td>
			</tr>`).join("");

		history.body.html(`
			<div class="table-responsive">
					<table class="table table-bordered table-sm small mb-0">
						<thead><tr>
							<th>${__("Date")}</th><th>رقم الحجز</th><th>${__("Service Unit")}</th>
							<th>${__("Practitioner")}</th><th>${__("Services")}</th><th>${__("Total")}</th>
							<th>${__("Paid Amount")}</th><th>${__("Outstanding Amount")}</th><th>${__("Payment Status")}</th>
						</tr></thead>
						<tbody>${body}</tbody>
					</table>
			</div>`);
	}).catch(() => {
		if (frm.doc.patient === requested_patient) {
			history.body.html(`<div class="text-danger small">${__("Could not load previous patient bookings")}</div>`);
		}
	});
}

function configure_patient_history_toggle(frm, history) {
	const head = history.section.find(".section-head").first();
	if (!head.length) return;
	if (!head.find(".maghfira-history-toggle-icon").length) {
		head.prepend('<span class="maghfira-history-toggle-icon" style="display:inline-block;width:18px">◀</span>');
	}
	head.css("cursor", "pointer").attr("title", "اضغط لإظهار أو إخفاء حجوزات المريض");
	head.off("click.maghfiraPatientHistory").on("click.maghfiraPatientHistory", event => {
		event.preventDefault();
		event.stopPropagation();
		const collapsed = history.section.attr("data-maghfira-history-expanded") === "1";
		set_patient_history_collapsed(history, collapsed);
		if (!collapsed) render_patient_booking_history(frm);
	});
}

function set_patient_history_collapsed(history, collapsed) {
	const panel = history.body.closest(".section-body");
	history.section.attr("data-maghfira-history-expanded", collapsed ? "0" : "1");
	panel.toggle(!collapsed);
	history.section.find(".maghfira-history-toggle-icon").first().text(collapsed ? "◀" : "▼");
}

function get_patient_history_wrapper(frm) {
	const history_field = frm.get_field("custom_patient_booking_history_html");
	if (history_field && history_field.$wrapper && history_field.$wrapper.length) {
		frm.toggle_display("custom_patient_booking_history_section", Boolean(frm.doc.patient));
		frm.toggle_display("custom_patient_booking_history_html", Boolean(frm.doc.patient));
		let body = history_field.$wrapper.find('[data-maghfira-patient-history-body="1"]');
		if (!body.length) {
			history_field.$wrapper.empty().append(
				'<div data-maghfira-patient-history-body="1"></div>',
			);
			body = history_field.$wrapper.find('[data-maghfira-patient-history-body="1"]');
		}
		return {
			section: history_field.$wrapper.closest(".form-section"),
			body,
		};
	}

	// Fallback for a form opened before the custom field metadata is refreshed.
	const form_wrapper = frm.wrapper ? $(frm.wrapper) : $(frm.layout && frm.layout.wrapper);
	if (!form_wrapper || !form_wrapper.length) return null;
	let section = form_wrapper.find('[data-maghfira-patient-history="1"]');
	if (!section.length) {
		section = $(`
			<div class="form-section card-section" data-maghfira-patient-history="1" style="display:none">
				<div class="section-head">${__("Patient Bookings During Last 60 Days")}</div>
				<div class="section-body">
					<div class="form-column col-sm-12">
						<div class="frappe-control">
							<div class="control-input-wrapper">
								<div data-maghfira-patient-history-body="1"></div>
							</div>
						</div>
					</div>
				</div>
			</div>`);

		const next_field = frm.get_field("source_section") || frm.get_field("services_section");
		const next_section = next_field && next_field.$wrapper.closest(".form-section");
		if (next_section && next_section.length) {
			section.insertBefore(next_section);
		} else if (frm.layout && frm.layout.wrapper) {
			section.appendTo($(frm.layout.wrapper));
		} else {
			// The form layout may still be drawing. The scheduled retry will insert
			// the section as soon as the standard sections are available.
			frm.__patient_history_retry_count = (frm.__patient_history_retry_count || 0) + 1;
			if (frm.__patient_history_retry_count <= 4) {
				schedule_patient_booking_history(frm);
			}
			return null;
		}
		frm.__patient_history_retry_count = 0;
	}
	return {
		section,
		body: section.find('[data-maghfira-patient-history-body="1"]'),
	};
}

frappe.ui.form.on("Reception Booking Service", {
	appointment_type(frm, cdt, cdn) {
		fetch_service_details(frm, cdt, cdn);
	},
	qty(frm, cdt, cdn) {
		calculate_service_amount(frm, cdt, cdn);
	},
	rate(frm, cdt, cdn) {
		calculate_service_amount(frm, cdt, cdn);
	},
	discount_amount(frm, cdt, cdn) {
		calculate_service_amount(frm, cdt, cdn);
	},
	services_remove(frm) {
		calculate_totals(frm);
	},
});

function fetch_service_details(frm, cdt, cdn) {
	const row = locals[cdt][cdn];
	const target = frm.doc.service_unit || frm.doc.department || frm.doc.practitioner;
	if (!row.appointment_type || !target || !frm.doc.company) return Promise.resolve();

	return frappe
		.call({
			method: "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.get_service_details",
			args: {
				appointment_type: row.appointment_type,
				company: frm.doc.company,
				appointment_for: frm.doc.appointment_for,
				service_unit: frm.doc.service_unit,
				department: frm.doc.department,
				practitioner: frm.doc.practitioner,
			},
			freeze: false,
		})
		.then(r => {
			if (!r.message) return;
			const values = {
				service_item: r.message.service_item,
				rate: r.message.rate,
				duration: r.message.duration,
				income_account: r.message.income_account,
			};
			return Promise.all(
				Object.entries(values).map(([fieldname, value]) =>
					frappe.model.set_value(cdt, cdn, fieldname, value),
				),
			).then(() => calculate_service_amount(frm, cdt, cdn));
		});
}

function refresh_all_service_details(frm) {
	return Promise.all(
		(frm.doc.services || []).map(row => fetch_service_details(frm, row.doctype, row.name)),
	);
}

function clear_service_details(frm) {
	(frm.doc.services || []).forEach(row => {
		["service_item", "rate", "amount", "income_account", "duration"].forEach(fieldname => {
			frappe.model.set_value(row.doctype, row.name, fieldname, null);
		});
	});
	calculate_totals(frm);
}

async function refresh_staff_discount(frm) {
	if (frm.doc.invoiced || frm.doc.status === "Cancelled") return;
	const request = (frm.__staff_discount_request || 0) + 1;
	frm.__staff_discount_request = request;
	const previous = flt(frm.doc.staff_discount_percent);
	const response = await frappe.call({
		method: "maghfira_healthcare.staff_discounts.get_booking_discount",
		args: {
			patient: frm.doc.patient || null,
			service_unit: frm.doc.appointment_for === "Service Unit" ? frm.doc.service_unit : null,
		},
	});
	if (request !== frm.__staff_discount_request || frm.doc.invoiced) return;
	const policy = response.message || { category: "عادي", percentage: 0 };
	await frm.set_value("staff_category", policy.category);
	await frm.set_value("staff_discount_percent", policy.percentage);
	for (const row of frm.doc.services || []) {
		if (previous > 0 && !flt(policy.percentage)) row.discount_amount = 0;
		await calculate_service_amount(frm, row.doctype, row.name);
	}
	frm.refresh_field("services");
	apply_service_financial_permissions(frm);
}

function calculate_service_amount(frm, cdt, cdn) {
	const row = locals[cdt][cdn];
	const gross = flt(row.qty) * flt(row.rate);
	if (!frm.doc.invoiced && flt(frm.doc.staff_discount_percent) > 0) {
		row.discount_amount = flt(gross * flt(frm.doc.staff_discount_percent) / 100, precision("discount_amount", row));
		frm.refresh_field("services");
	}
	return frappe.model
		.set_value(cdt, cdn, "amount", gross - flt(row.discount_amount))
		.then(() => calculate_totals(frm));
}

function calculate_totals(frm) {
	const services = frm.doc.services || [];
	const total = services.reduce((sum, row) => {
		const gross = flt(row.qty) * flt(row.rate);
		return sum + gross - flt(row.discount_amount);
	}, 0);
	frm.set_value("total", total);
	frm.set_value(
		"total_duration",
		services.reduce((total, row) => total + flt(row.qty) * flt(row.duration), 0),
	);
	if (!frm.doc.invoiced) {
		const original_paid_amount = flt(frm.doc.amendment_original_paid_amount);
		if (original_paid_amount > 0) {
			frm.set_value("amendment_refund_amount", Math.max(original_paid_amount - total, 0));
			frm.set_value("paid_amount", Math.min(original_paid_amount, total));
		} else {
			frm.set_value("amendment_refund_amount", 0);
		}
		const paid_amount = original_paid_amount > 0
			? Math.min(original_paid_amount, total)
			: flt(frm.doc.paid_amount);
		const outstanding_amount = Math.max(total - paid_amount, 0);
		frm.set_value("outstanding_amount", outstanding_amount);
		frm.set_value(
			"status",
			paid_amount <= 0 ? "Unpaid" : (outstanding_amount > 0 ? "Partly Paid" : "Paid"),
		);
	}
}

async function show_payment_dialog(frm) {
	const amount_due = frm.doc.outstanding_amount;
	const response = await frappe.call({
		method: "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.get_reception_user_payment_defaults",
		args: { company: frm.doc.company },
		freeze: false,
	});
	const defaults = response.message || {};
	if (!defaults.cash_account) {
		frappe.msgprint({
			title: "خزنة المستخدم غير محددة",
			message: "يجب تحديد حساب الخزنة / البنك الافتراضي في بيانات المستخدم قبل تسجيل أي تحصيل.",
			indicator: "red",
		});
		return;
	}
	const dialog = new frappe.ui.Dialog({
		title: __("Make Payment"),
		fields: [
			{
				fieldname: "mode_of_payment",
				fieldtype: "Link",
				options: "Mode of Payment",
				label: __("Mode of Payment"),
				reqd: 1,
				default: defaults.mode_of_payment || frm.doc.mode_of_payment,
			},
			{
				fieldname: "cash_account",
				fieldtype: "Link",
				options: "Account",
				label: __("Cash / Bank Account"),
				reqd: 1,
				default: defaults.cash_account,
				read_only: 1,
			},
			{
				fieldname: "paid_amount",
				fieldtype: "Currency",
				label: __("Paid Amount"),
				reqd: 1,
				default: amount_due,
			},
		],
		primary_action_label: __("Make Payment"),
		async primary_action(values) {
			if (flt(values.paid_amount) > flt(amount_due)) {
				frappe.msgprint(__("Paid Amount cannot exceed the amount due"));
				return;
			}
			dialog.disable_primary_action();
			if (frm.doc.invoiced) {
				create_additional_payment(frm, values, dialog);
			} else {
				create_invoice(frm, values, dialog);
			}
		},
	});
	dialog.show();
}

function create_additional_payment(frm, payment, dialog) {
	frappe.call({
		method: "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.create_payment_entry",
		args: {
			booking_name: frm.doc.name,
			mode_of_payment: payment.mode_of_payment,
			cash_account: payment.cash_account,
			paid_amount: payment.paid_amount,
		},
		freeze: true,
		freeze_message: __("Creating Payment Entry..."),
		callback(r) {
			if (r.message) {
				dialog.hide();
				frappe.show_alert({
					message: __("Payment Entry {0} created", [r.message]),
					indicator: "green",
				});
				frm.reload_doc();
			}
		},
		error() {
			dialog.enable_primary_action();
		},
	});
}

function create_invoice(frm, payment, dialog) {
	frappe.call({
		method: "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.create_sales_invoice",
		args: {
			booking_name: frm.doc.name,
			mode_of_payment: payment.mode_of_payment,
			cash_account: payment.cash_account,
			paid_amount: payment.paid_amount,
		},
		freeze: true,
		freeze_message: __("Creating Sales Invoice..."),
		callback(r) {
			if (r.message) {
				dialog.hide();
				frappe.show_alert({
					message: __("Sales Invoice {0} created", [r.message]),
					indicator: "green",
				});
				frm.reload_doc();
			}
		},
		error() {
			dialog.enable_primary_action();
		},
	});
}

function cancel_booking(frm) {
	const dialog = new frappe.ui.Dialog({
		title: "الإلغاء والمرتجع",
		fields: [
			{
				fieldname: "action_type",
				label: "نوع العملية",
				fieldtype: "Select",
				options: "إلغاء الخدمة بالكامل\nمرتجع دفعة مع بقاء الخدمة",
				default: "إلغاء الخدمة بالكامل",
				reqd: 1,
			},
			{
				fieldname: "amount",
				label: "المبلغ المرتجع",
				fieldtype: "Currency",
				mandatory_depends_on: "eval:doc.action_type=='مرتجع دفعة مع بقاء الخدمة'",
				depends_on: "eval:doc.action_type=='مرتجع دفعة مع بقاء الخدمة'",
				default: flt(frm.doc.paid_amount),
				description: `أقصى مبلغ: ${format_currency(frm.doc.paid_amount)}`,
			},
			{
				fieldname: "reason",
				label: "سبب الإلغاء أو المرتجع",
				fieldtype: "Small Text",
				reqd: 1,
			},
		],
		primary_action_label: "تنفيذ",
		primary_action(values) {
			const is_payment_refund = values.action_type === "مرتجع دفعة مع بقاء الخدمة";
			if (is_payment_refund && (flt(values.amount) <= 0 || flt(values.amount) > flt(frm.doc.paid_amount))) {
				frappe.msgprint("أدخل مبلغًا أكبر من صفر ولا يتجاوز المبلغ المدفوع");
				return;
			}
			frappe.confirm(
				is_payment_refund
					? "تأكيد رد المبلغ مع بقاء الخدمة والمديونية؟"
					: "تأكيد إلغاء الحجز والخدمة بالكامل؟",
				() => {
					dialog.disable_primary_action();
					frappe.call({
						method: is_payment_refund
							? "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.refund_booking_payment"
							: "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.cancel_booking",
						args: is_payment_refund
							? { booking_name: frm.doc.name, amount: values.amount, reason: values.reason }
							: { booking_name: frm.doc.name, cancellation_reason: values.reason },
						freeze: true,
						freeze_message: "جارٍ تنفيذ العملية المحاسبية...",
						callback() {
							dialog.hide();
							frm.reload_doc();
						},
						error() {
							dialog.enable_primary_action();
						},
					});
				},
			);
		},
	});
	dialog.show();
}
