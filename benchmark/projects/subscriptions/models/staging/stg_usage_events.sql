select
    event_id,
    account_id,
    cast(event_date as date) as event_date,
    feature,
    quantity
from {{ source('raw', 'usage_events') }}
