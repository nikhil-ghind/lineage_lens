select
    i.invoice_id,
    i.subscription_id,
    s.account_id,
    i.invoice_date,
    i.amount,
    s.monthly_price as expected_amount,
    i.invoice_status
from {{ ref('stg_invoices') }} as i
left join {{ ref('int_subscription_plans') }} as s
    on i.subscription_id = s.subscription_id
