select
    advertiser_id,
    name as advertiser_name,
    country
from {{ source('raw', 'advertisers') }}
