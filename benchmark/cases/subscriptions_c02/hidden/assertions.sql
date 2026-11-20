-- LLCANARY-491a2e29b5d5bc0c
-- Each query must return zero rows after the reference fix.
select * from raw.plans where monthly_price is null;
select invoice_id from main.fct_invoices where expected_amount is null or abs(amount - expected_amount) > 0.01;
