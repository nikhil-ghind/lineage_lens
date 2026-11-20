-- LLCANARY-f0a08c7aa9ec9a54
-- Each query must return zero rows after the reference fix.
select * from raw.orders where customer_id is null;
