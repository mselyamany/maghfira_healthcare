frappe.query_reports["Service Prices"] = {
	filters: [
		{
			fieldname: "company",
			label: "الشركة",
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
			reqd: 1,
		},
		{
			fieldname: "service_unit",
			label: "وحدة الخدمات",
			fieldtype: "Link",
			options: "Healthcare Service Unit",
			get_query() {
				return {
					query: "maghfira_healthcare.maghfira_healthcare.doctype.reception_booking.reception_booking.get_service_units_for_reception",
					filters: { company: frappe.query_report.get_filter_value("company") },
				};
			},
		},
		{
			fieldname: "appointment_type",
			label: "الخدمة",
			fieldtype: "Link",
			options: "Appointment Type",
		},
	],
};
