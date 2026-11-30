select
    event_id,
    account_id,
    event_type,
    cast(event_count as integer) as event_count,
    cast(event_date as date) as event_date
from {{ source('raw', 'events') }}
where event_type in ({{ "'" ~ var('tracked_event_types') | join("', '") ~ "'" }})
