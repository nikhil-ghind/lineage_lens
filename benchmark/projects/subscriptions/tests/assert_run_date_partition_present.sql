-- The invoice partition for the scheduled run date must have landed.
select max(invoice_date) as latest_partition
from {{ ref('stg_invoices') }}
having max(invoice_date) < cast('{{ var("run_date") }}' as date)
    or max(invoice_date) is null
