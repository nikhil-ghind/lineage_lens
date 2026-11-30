select
    trip_id,
    driver_id,
    rider_id,
    cast(trip_date as date) as trip_date,
    cast(distance_km as decimal(10, 2)) as distance_km,
    duration_min,
    trip_status
from {{ source('raw', 'trips') }}
where trip_status in ({{ "'" ~ var('valid_trip_statuses') | join("', '") ~ "'" }})
  and distance_km >= {{ var('min_trip_distance_km') }}
