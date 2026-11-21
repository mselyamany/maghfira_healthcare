frappe.query_reports["Patient Account Statement"] = {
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
			fieldname: "patient",
			label: "المريض",
			fieldtype: "Link",
			options: "Patient",
			reqd: 1,
		},
		{
			fieldname: "from_date",
			label: "من",
			fieldtype: "Date",
			default: frappe.datetime.add_months(frappe.datetime.get_today(), -1),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: "إلى",
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
	],
};
