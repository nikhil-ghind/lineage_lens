-- LLCANARY-6e23741ccb62322d
-- Each query must return zero rows after the reference fix.
select 1 from (select count(*) as n from raw.impressions where cast(event_ts as date) = date '2026-11-01') where n = 0;
