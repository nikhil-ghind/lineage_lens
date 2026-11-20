-- LLCANARY-e8a27a2e62bfc81a
-- Each query must return zero rows after the reference fix.
select 1 from (select count(*) as n from main.int_subscription_plans) where n = 0;
select invoice_id from main.fct_invoices where expected_amount is null or abs(amount - expected_amount) > 0.01;
