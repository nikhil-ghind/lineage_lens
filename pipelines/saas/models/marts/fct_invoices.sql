select
    i.invoice_id,
    i.subscription_id,
    i.account_id,
    a.account_name,
    a.region,
    i.plan,
    i.amount_usd,
    i.invoice_status,
    i.invoice_date
from {{ ref('int_invoices_with_plan') }} as i
left join {{ ref('dim_accounts') }} as a on i.account_id = a.account_id
