# Maghfira Healthcare

An extension app for Frappe, ERPNext, and Marley Healthcare v16. It adds a reception booking workflow with multiple Appointment Type services and a separate income account for every Sales Invoice line.

The booking keeps the company, date, time, patient, source, referring practitioner, payment, and notes. Services can be booked for a Healthcare Service Unit, Medical Department, or Healthcare Practitioner. It intentionally has no practitioner schedule or availability-slot logic.

## Service setup

For every service used at reception:

1. Open **Appointment Type**.
2. In **Appointment Type Service Items**, configure the outpatient billing item and rate for the selected Service Unit or Department. A generic row is also supported.
3. In the billing Item, configure its company-specific **Default Income Account** under Item Defaults.

Reception Booking gets the billing item, rate, and duration from Appointment Type, then gets the company-specific income account from that Item's defaults. One Sales Invoice is created with one line per booked service.

Each service row supports a fixed discount amount and displays its net amount. The discount is distributed per unit on the Sales Invoice line when quantity is greater than one. The income account is hidden from the compact grid but remains visible when the row is opened. Billing items are validated as enabled sales items before booking or invoicing.

When collecting payment, the receptionist selects both the Mode of Payment and the company Cash/Bank Account. That account is copied to the Sales Invoice payment row.

The booking shows `Unpaid`, `Partly Paid`, or `Paid`, together with the outstanding amount. These values synchronize automatically when its Sales Invoice or a Payment Entry is submitted or cancelled.

After a partially paid invoice is created, Make Payment remains available while an outstanding amount exists. Additional collections create Payment Entries against the existing Sales Invoice rather than creating duplicate invoices.

After creating either document, the receptionist remains on Reception Booking. The booking reloads in place to show its updated payment status and outstanding amount.

A direct Cancel button cancels single-purpose Payment Entries first, then the Sales Invoice, and finally marks the Reception Booking as Cancelled. It refuses to cancel a Payment Entry that also allocates money to unrelated documents.

The user who created the booking is stored automatically and shown in the booking list. Healthcare Practitioner is always visible: it is optional for Service Unit or Department bookings and required when the booking target is Practitioner.

The app includes an Arabic 80 mm thermal print format named **Reception Booking Receipt**. It prints the company logo, visit and daily queue numbers, date and weekday, patient and practitioner, service prices and fixed discounts, paid amount, outstanding amount, and clinic address. The queue number is assigned automatically per day and booking target.

## Install

```bash
bench get-app /path/to/maghfira_healthcare
bench --site your-site install-app maghfira_healthcare
bench --site your-site migrate
bench build --app maghfira_healthcare
```

The app requires `erpnext` and `healthcare` to be installed first.
