select
    account_id,
    count(event_id) as event_rows,
    sum(event_count) as total_events,
    count(distinct event_date) as active_days
from {{ ref('stg_events') }}
group by account_id
