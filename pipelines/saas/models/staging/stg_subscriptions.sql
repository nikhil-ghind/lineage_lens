select
    subscription_id,
    account_id,
    plan,
    seats,
    sub_status,
    cast(start_date as date) as start_date
from {{ source('raw', 'subscriptions') }}
where sub_status in ({{ "'" ~ var('billable_statuses') | join("', '") ~ "'" }})
