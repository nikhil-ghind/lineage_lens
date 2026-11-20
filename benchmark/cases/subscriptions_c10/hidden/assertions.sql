-- LLCANARY-0530f636e8b5413c
-- Each query must return zero rows after the reference fix.
select 1 from (select count(*) as n from raw.subscriptions where cast(started_at as date) = date '2026-11-01') where n = 0;
