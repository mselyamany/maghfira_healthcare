frappe.query_reports["Cash Movement Statement"] = {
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
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: "إلى",
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{
			fieldname: "cash_account",
			label: "الخزنة",
			fieldtype: "Link",
			options: "Account",
			reqd: 1,
			get_query() {
				return {
					filters: {
						company: frappe.query_report.get_filter_value("company"),
						is_group: 0,
						root_type: "Asset",
						account_type: ["in", ["Cash", "Bank"]],
					},
				};
			},
		},
		{
			fieldname: "mode_of_payment",
			label: "طريقة السداد",
			fieldtype: "Link",
			options: "Mode of Payment",
		},
		{
			fieldname: "service_unit",
			label: "الفرع / وحدة الخدمات",
			fieldtype: "Link",
			options: "Healthcare Service Unit",
		},
	],
};
