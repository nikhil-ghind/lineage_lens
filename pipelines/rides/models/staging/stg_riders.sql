select
    rider_id,
    rider_name,
    home_city,
    cast(signup_date as date) as signup_date
from {{ source('raw', 'riders') }}
