-- LLCANARY-ad37faa05cab52ad
-- Each query must return zero rows after the reference fix.
select 1 from (select count(*) as n from raw.payments where cast(paid_at as date) = date '2026-11-01') where n = 0;
