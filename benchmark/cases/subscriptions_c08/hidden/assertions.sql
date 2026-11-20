-- LLCANARY-c38fc9015ec5251b
-- Each query must return zero rows after the reference fix.
select invoice_id from main.fct_invoices group by invoice_id having count(*) > 1;
