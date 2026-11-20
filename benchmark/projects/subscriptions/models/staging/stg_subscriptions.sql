select
    subscription_id,
    account_id,
    plan_id,
    status,
    cast(started_at as date) as started_at
from {{ source('raw', 'subscriptions') }}
