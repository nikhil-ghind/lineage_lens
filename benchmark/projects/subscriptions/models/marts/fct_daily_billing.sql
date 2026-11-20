select
    invoice_date,
    count(*) as n_invoices,
    sum(amount) as billed
from {{ ref('fct_invoices') }}
group by invoice_date
