select
    driver_id,
    trip_date,
    count(trip_id) as trip_count,
    sum(distance_km) as total_distance_km,
    sum(fare_total) as gross_fares,
    sum(tip_total) as gross_tips
from {{ ref('int_trips_enriched') }}
group by driver_id, trip_date
