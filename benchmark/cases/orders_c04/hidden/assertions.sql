-- LLCANARY-d5d7b3efa112b24c
-- Each query must return zero rows after the reference fix.
select 1 from (select count(*) as n from raw.orders where cast(order_date as date) = date '2026-11-01') where n = 0;
