select
    invoice_date,
    count(invoice_id) as invoice_count,
    sum(case when invoice_status = 'paid' then amount_usd else 0 end) as paid_revenue,
    sum(amount_usd) as billed_revenue
from {{ ref('int_invoices_with_plan') }}
group by invoice_date
