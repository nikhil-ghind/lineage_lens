select
    i.invoice_id,
    i.subscription_id,
    s.account_id,
    s.plan,
    s.sub_status,
    i.amount_usd,
    i.invoice_status,
    i.invoice_date
from {{ ref('stg_invoices') }} as i
left join {{ ref('stg_subscriptions') }} as s on i.subscription_id = s.subscription_id
