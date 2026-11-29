with subs as (
    select account_id, count(subscription_id) as subscription_count, sum(seats) as total_seats
    from {{ ref('stg_subscriptions') }}
    group by account_id
)

select
    a.account_id,
    a.account_name,
    a.total_events,
    a.active_days,
    coalesce(s.subscription_count, 0) as subscription_count,
    coalesce(s.total_seats, 0) as total_seats
from {{ ref('dim_accounts') }} as a
left join subs as s on a.account_id = s.account_id
