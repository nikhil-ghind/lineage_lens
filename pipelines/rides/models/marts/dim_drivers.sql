select
    driver_id,
    driver_name,
    city,
    vehicle_type,
    onboarded_date
from {{ ref('stg_drivers') }}
