select
    trip_date,
    count(trip_id) as trip_count,
    count(distinct driver_id) as active_drivers,
    count(distinct rider_id) as active_riders,
    sum(case when is_long_trip then 1 else 0 end) as long_trips,
    sum(fare_total) as gross_fares
from {{ ref('int_trips_enriched') }}
group by trip_date
