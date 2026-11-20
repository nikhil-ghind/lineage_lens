-- LLCANARY-999a3021063b9620
-- Each query must return zero rows after the reference fix.
select payment_id from main.stg_payments group by payment_id having count(*) > 1;
select order_id from main.fct_orders where abs(order_total - amount_paid) > 0.01 or order_total is null or amount_paid is null;
