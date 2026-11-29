select
    account_id,
    account_name,
    industry,
    region,
    cast(created_date as date) as created_date
from {{ source('raw', 'accounts') }}
