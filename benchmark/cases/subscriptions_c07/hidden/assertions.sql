-- LLCANARY-035c091935ad9fa8
-- Each query must return zero rows after the reference fix.
select subscription_id from main.stg_subscriptions group by subscription_id having count(*) > 1;
select invoice_id from main.fct_invoices where expected_amount is null or abs(amount - expected_amount) > 0.01;
