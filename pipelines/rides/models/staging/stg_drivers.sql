select
    driver_id,
    driver_name,
    city,
    vehicle_type,
    cast(onboarded_date as date) as onboarded_date
from {{ source('raw', 'drivers') }}
