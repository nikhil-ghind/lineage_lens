select
    plan,
    count(distinct subscription_id) as subscriptions_billed,
    count(invoice_id) as invoice_count,
    sum(amount_usd) as billed_revenue,
    sum(case when sub_status = '{{ var("churn_status") }}' then amount_usd else 0 end)
        as churned_revenue
from {{ ref('int_invoices_with_plan') }}
group by plan
