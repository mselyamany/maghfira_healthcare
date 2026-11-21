frappe.query_reports["Doctor Revenue Statement"] = {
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
			fieldname: "period_type",
			label: "نوع الفترة",
			fieldtype: "Select",
			options: "يومي\nشهري",
			default: "يومي",
			reqd: 1,
		},
		{
			fieldname: "period_date",
			label: "التاريخ / الشهر",
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{
			fieldname: "practitioner",
			label: "الطبيب",
			fieldtype: "Link",
			options: "Healthcare Practitioner",
		},
		{
			fieldname: "service_unit",
			label: "وحدة الخدمات",
			fieldtype: "Link",
			options: "Healthcare Service Unit",
			get_query() {
				return { filters: { company: frappe.query_report.get_filter_value("company") } };
			},
		},
	],
};
