-- LLCANARY-c7ed9f15134de36b
-- Each query must return zero rows after the reference fix.
select order_id from main.int_order_totals group by order_id having count(*) > 1;
select order_id from main.fct_orders group by order_id having count(*) > 1;
