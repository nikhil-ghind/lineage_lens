select
    impression_id,
    campaign_id,
    cast(event_ts as timestamp) as impression_ts,
    cast(cost as decimal(12, 4)) as cost
from {{ source('raw', 'impressions') }}
