import frappe
from frappe import _
from frappe.utils import getdate
from maghfira_healthcare.security import add_laboratory_condition


def execute(filters=None):
	filters = frappe._dict(filters or {})
	_validate_filters(filters)
	data = _get_data(filters)
	total_revenue = sum(row.paid_revenue or 0 for row in data)
	summary = [
		{
			"label": "إجمالي الإيراد المحصل",
			"value": total_revenue,
			"datatype": "Currency",
			"indicator": "Green" if total_revenue >= 0 else "Red",
		},
		{
			"label": "عدد حسابات الإيراد",
			"value": len(data),
			"datatype": "Int",
			"indicator": "Blue",
		},
	]
	for row in data:
		summary.append(
			{
				"label": row.account_name or row.income_account,
				"value": row.paid_revenue,
				"datatype": "Currency",
				"indicator": "Green" if (row.paid_revenue or 0) >= 0 else "Red",
			}
		)
	return _get_columns(), data, None, None, summary


def _validate_filters(filters):
	for fieldname in ("company", "from_date", "to_date"):
		if not filters.get(fieldname):
			frappe.throw(_("{0} is required").format(_(fieldname.replace("_", " ").title())))
	if getdate(filters.from_date) > getdate(filters.to_date):
		frappe.throw(_("From Date cannot be after To Date"))
	if filters.income_account:
		account = frappe.db.get_value(
			"Account",
			filters.income_account,
			["company", "root_type", "is_group"],
			as_dict=True,
		)
		if not account or account.company != filters.company or account.root_type != "Income":
			frappe.throw(_("Select an Income Account for the selected company"))


def _get_data(filters):
	conditions = [
		"invoice.company = %(company)s",
		"invoice.docstatus = 1",
		"account.root_type = 'Income'",
		"receipt.posting_date between %(from_date)s and %(to_date)s",
		"abs(receipt.collected_amount) > 0.005",
		"income_total.total > 0.005",
	]
	values = {
		"company": filters.company,
		"from_date": filters.from_date,
		"to_date": filters.to_date,
	}
	if filters.income_account:
		conditions.append("item.income_account = %(income_account)s")
		values["income_account"] = filters.income_account
	add_laboratory_condition(
		conditions, values, "coalesce(booking.service_unit, item.service_unit)"
	)

	return frappe.db.sql(
		f"""
		select
			item.income_account,
			account.account_name,
			count(distinct invoice.name) as invoice_count,
			sum(
				receipt.collected_amount
				* abs(item.base_net_amount)
				/ income_total.total
			) as paid_revenue
		from (
			select
				direct_receipt.voucher_no as invoice,
				direct_receipt.posting_date,
				direct_receipt.collected_amount
			from (
				select
					gl.voucher_no,
					gl.posting_date,
					sum(gl.debit - gl.credit) as collected_amount
				from `tabGL Entry` gl
				inner join `tabAccount` cash_account on cash_account.name = gl.account
				where gl.company = %(company)s
					and gl.voucher_type = 'Sales Invoice'
					and gl.docstatus = 1
					and ifnull(gl.is_cancelled, 0) = 0
					and cash_account.root_type = 'Asset'
					and cash_account.account_type in ('Cash', 'Bank')
				group by gl.voucher_no, gl.posting_date
				having abs(sum(gl.debit - gl.credit)) > 0.005
			) direct_receipt

			union all

			select
				reference.reference_name as invoice,
				payment_receipt.posting_date,
				payment_receipt.collected_amount
				* reference.allocated_amount / allocation.total_allocated as collected_amount
			from (
				select
					gl.voucher_no,
					gl.posting_date,
					sum(gl.debit - gl.credit) as collected_amount
				from `tabGL Entry` gl
				inner join `tabAccount` cash_account on cash_account.name = gl.account
				where gl.company = %(company)s
					and gl.voucher_type = 'Payment Entry'
					and gl.docstatus = 1
					and ifnull(gl.is_cancelled, 0) = 0
					and cash_account.root_type = 'Asset'
					and cash_account.account_type in ('Cash', 'Bank')
				group by gl.voucher_no, gl.posting_date
				having abs(sum(gl.debit - gl.credit)) > 0.005
			) payment_receipt
			inner join `tabPayment Entry Reference` reference
				on reference.parent = payment_receipt.voucher_no
				and reference.reference_doctype = 'Sales Invoice'
				and reference.docstatus = 1
			inner join (
				select parent, sum(allocated_amount) as total_allocated
				from `tabPayment Entry Reference`
				where reference_doctype = 'Sales Invoice' and docstatus = 1
				group by parent
				having sum(allocated_amount) > 0.005
			) allocation on allocation.parent = reference.parent

			union all

			select
				reference.reference_name as invoice,
				refund.posting_date,
				refund.collected_amount
			from (
				select
					gl.voucher_no,
					gl.posting_date,
					sum(gl.debit - gl.credit) as collected_amount
				from `tabGL Entry` gl
				inner join `tabAccount` cash_account on cash_account.name = gl.account
				where gl.company = %(company)s
					and gl.voucher_type = 'Journal Entry'
					and gl.docstatus = 1
					and ifnull(gl.is_cancelled, 0) = 0
					and cash_account.root_type = 'Asset'
					and cash_account.account_type in ('Cash', 'Bank')
				group by gl.voucher_no, gl.posting_date
				having sum(gl.debit - gl.credit) < -0.005
			) refund
			inner join `tabJournal Entry Account` reference
				on reference.parent = refund.voucher_no
				and reference.reference_type = 'Sales Invoice'
				and ifnull(reference.reference_name, '') != ''
		) receipt
		inner join `tabSales Invoice` invoice on invoice.name = receipt.invoice
		inner join `tabSales Invoice Item` item on item.parent = invoice.name
		left join `tabReception Booking` booking
			on booking.ref_sales_invoice = coalesce(invoice.return_against, invoice.name)
		inner join `tabAccount` account on account.name = item.income_account
		inner join (
			select income_item.parent, sum(abs(income_item.base_net_amount)) as total
			from `tabSales Invoice Item` income_item
			inner join `tabAccount` income_account on income_account.name = income_item.income_account
			where income_account.root_type = 'Income'
			group by income_item.parent
		) income_total on income_total.parent = invoice.name
		where {' and '.join(conditions)}
		group by item.income_account, account.account_name
		order by item.income_account
		""",
		values,
		as_dict=True,
	)


def _get_columns():
	return [
		{
			"label": "حساب الإيراد",
			"fieldname": "income_account",
			"fieldtype": "Link",
			"options": "Account",
			"width": 260,
		},
		{"label": "اسم الحساب", "fieldname": "account_name", "fieldtype": "Data", "width": 190},
		{"label": "عدد فواتير المبيعات", "fieldname": "invoice_count", "fieldtype": "Int", "width": 150},
		{"label": "الإيراد المحصل", "fieldname": "paid_revenue", "fieldtype": "Currency", "width": 180},
	]
