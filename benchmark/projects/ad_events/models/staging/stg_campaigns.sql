select
    campaign_id,
    advertiser_id,
    channel,
    cast(daily_budget as decimal(12, 2)) as daily_budget,
    cast(start_date as date) as start_date
from {{ source('raw', 'campaigns') }}
