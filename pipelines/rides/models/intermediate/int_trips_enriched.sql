select
    t.trip_id,
    t.driver_id,
    t.rider_id,
    t.trip_date,
    t.trip_status,
    t.distance_km,
    t.duration_min,
    t.distance_km >= {{ var('long_trip_km') }} as is_long_trip,
    coalesce(f.fare_count, 0) as fare_count,
    coalesce(f.fare_total, 0) as fare_total,
    coalesce(f.tip_total, 0) as tip_total
from {{ ref('stg_trips') }} as t
left join {{ ref('int_trip_fares') }} as f on t.trip_id = f.trip_id
