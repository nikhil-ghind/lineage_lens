-- LLCANARY-c4ee3c3b87534dd6
-- Each query must return zero rows after the reference fix.
select 1 from (select count(*) as n from main.stg_payments) where n = 0;
select order_id from main.fct_orders where amount_paid is null;
