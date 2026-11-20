select
    s.subscription_id,
    s.account_id,
    s.status,
    s.started_at,
    p.plan_name,
    cast(p.monthly_price as decimal(12, 2)) as monthly_price
from {{ ref('stg_subscriptions') }} as s
left join {{ ref('stg_plans') }} as p
    on s.plan_id = p.plan_id
