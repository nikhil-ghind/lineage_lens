select
    click_id,
    impression_id,
    cast(event_ts as timestamp) as click_ts
from {{ source('raw', 'clicks') }}
