-- LLCANARY-47c0ac152ab76deb
-- Each query must return zero rows after the reference fix.
select 1 from (select count(*) as n from raw.invoices where cast(invoice_date as date) = date '2026-11-01') where n = 0;
