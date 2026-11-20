-- LLCANARY-9189fa0fec7159d2
-- Each query must return zero rows after the reference fix.
select invoice_id from main.stg_invoices group by invoice_id having count(*) > 1;
