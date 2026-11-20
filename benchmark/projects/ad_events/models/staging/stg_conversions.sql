select
    conversion_id,
    click_id,
    cast(event_ts as timestamp) as conversion_ts,
    cast(revenue as decimal(12, 2)) as revenue
from {{ source('raw', 'conversions') }}
