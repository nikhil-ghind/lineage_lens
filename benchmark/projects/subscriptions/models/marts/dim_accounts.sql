with subs as (
    select
        account_id,
        count(*) as n_subscriptions,
        sum(monthly_price) as mrr
    from {{ ref('int_subscription_plans') }}
    group by account_id
)

select
    a.account_id,
    a.email,
    a.country,
    coalesce(s.n_subscriptions, 0) as n_subscriptions,
    coalesce(s.mrr, 0) as mrr,
    coalesce(u.n_events, 0) as n_usage_events
from {{ ref('stg_accounts') }} as a
left join subs as s
    on a.account_id = s.account_id
left join {{ ref('int_account_usage') }} as u
    on a.account_id = u.account_id
