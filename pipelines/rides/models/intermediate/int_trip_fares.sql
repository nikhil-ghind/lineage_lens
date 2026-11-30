select
    trip_id,
    count(fare_id) as fare_count,
    sum(fare_amount) as fare_total,
    sum(tip_amount) as tip_total
from {{ ref('stg_fares') }}
group by trip_id
