select
    invoice_id,
    subscription_id,
    cast(amount_usd as decimal(12, 2)) as amount_usd,
    invoice_status,
    cast(invoice_date as date) as invoice_date
from {{ source('raw', 'invoices') }}
