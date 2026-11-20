select
    account_id,
    name as account_name,
    lower(email) as email,
    country,
    cast(created_at as timestamp) as created_at
from {{ source('raw', 'accounts') }}
