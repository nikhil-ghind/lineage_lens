select
    t.trip_id,
    t.driver_id,
    t.rider_id,
    d.driver_name,
    d.city as driver_city,
    t.trip_date,
    t.trip_status,
    t.distance_km,
    t.fare_total,
    t.tip_total
from {{ ref('int_trips_enriched') }} as t
left join {{ ref('dim_drivers') }} as d on t.driver_id = d.driver_id
