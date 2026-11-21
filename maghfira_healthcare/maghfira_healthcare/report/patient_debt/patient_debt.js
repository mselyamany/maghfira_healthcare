frappe.query_reports["Patient Debt"] = {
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
			fieldname: "from_date",
			label: "من",
			fieldtype: "Date",
			default: frappe.datetime.month_start(),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: "إلى / تاريخ المديونية",
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{
			fieldname: "patient",
			label: "المريض",
			fieldtype: "Link",
			options: "Patient",
		},
	],
};
