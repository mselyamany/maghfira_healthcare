frappe.ui.form.on("Healthcare Practitioner", {
	setup(frm) {
		frm.set_query("appointment_type", "custom_service_revenue_shares", () => ({
			query: "maghfira_healthcare.events.healthcare_practitioner.get_services_for_practitioner_units",
			filters: {
				service_units: (frm.doc.practitioner_schedules || [])
					.map(schedule => schedule.service_unit)
					.filter(Boolean),
			},
		}));
	},

	refresh(frm) {
		const rows = frm.doc.custom_service_revenue_shares || [];
		const appointment_types = rows.map(row => row.appointment_type).filter(Boolean);
		if (!appointment_types.length) return;
		frappe.call({
			method: "maghfira_healthcare.events.healthcare_practitioner.get_service_revenue_prices",
			args: {
				appointment_types,
				service_units: (frm.doc.practitioner_schedules || [])
					.map(schedule => schedule.service_unit)
					.filter(Boolean),
			},
			callback(r) {
				const prices = r.message || {};
				rows.forEach(row => {
					if (!row.appointment_type) return;
					frappe.model.set_value(row.doctype, row.name, "service_price", flt(prices[row.appointment_type]));
					recalculate_revenue_share(row.doctype, row.name, row.doctor_amount ? "doctor_amount" : "doctor_percentage");
				});
			},
		});
	},
});

frappe.ui.form.on("Practitioner Service Revenue Share", {
	appointment_type(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (!row.appointment_type) return;
		frappe.call({
			method: "maghfira_healthcare.events.healthcare_practitioner.get_service_revenue_price",
			args: {
				appointment_type: row.appointment_type,
				service_units: (frm.doc.practitioner_schedules || [])
					.map(schedule => schedule.service_unit)
					.filter(Boolean),
			},
			callback(r) {
				frappe.model.set_value(cdt, cdn, "service_price", flt(r.message));
				recalculate_revenue_share(cdt, cdn, "doctor_percentage");
			},
		});
	},

	doctor_percentage(frm, cdt, cdn) {
		recalculate_revenue_share(cdt, cdn, "doctor_percentage");
	},

	doctor_amount(frm, cdt, cdn) {
		recalculate_revenue_share(cdt, cdn, "doctor_amount");
	},
});

function recalculate_revenue_share(cdt, cdn, source) {
	const row = locals[cdt][cdn];
	if (!row || row.__updating_revenue_share) return;
	const price = flt(row.service_price);
	let doctor_percentage = flt(row.doctor_percentage);
	let doctor_amount = flt(row.doctor_amount);
	if (source === "doctor_amount") {
		doctor_amount = Math.min(Math.max(doctor_amount, 0), price);
		doctor_percentage = price ? doctor_amount * 100 / price : 0;
	} else {
		doctor_percentage = Math.min(Math.max(doctor_percentage, 0), 100);
		doctor_amount = price * doctor_percentage / 100;
	}
	row.__updating_revenue_share = true;
	Promise.resolve(frappe.model.set_value(cdt, cdn, {
		doctor_percentage,
		doctor_amount,
		center_percentage: 100 - doctor_percentage,
		center_amount: price - doctor_amount,
	})).finally(() => {
		row.__updating_revenue_share = false;
	});
}
