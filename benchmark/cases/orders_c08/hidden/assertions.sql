-- LLCANARY-0a7f567ab419fb81
-- Each query must return zero rows after the reference fix.
select 1 from (select count(*) as n from main.int_order_totals) where n = 0;
select order_id from main.fct_orders where abs(order_total - amount_paid) > 0.01 or order_total is null or amount_paid is null;
