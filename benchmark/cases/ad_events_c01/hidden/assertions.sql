-- LLCANARY-5dc64b19eb01f250
-- Each query must return zero rows after the reference fix.
select 1 from (select count(*) as n from main.stg_impressions) where n = 0;
