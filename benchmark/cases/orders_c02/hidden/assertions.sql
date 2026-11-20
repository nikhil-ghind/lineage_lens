-- LLCANARY-878e4067d0e281ed
-- Each query must return zero rows after the reference fix.
select * from raw.products where unit_price is null;
select order_id from main.fct_orders where abs(order_total - amount_paid) > 0.01 or order_total is null or amount_paid is null;
