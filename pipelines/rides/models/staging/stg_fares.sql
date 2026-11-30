select
    fare_id,
    trip_id,
    cast(fare_amount as decimal(10, 2)) as fare_amount,
    cast(tip_amount as decimal(10, 2)) as tip_amount,
    payment_type,
    cast(fare_date as date) as fare_date
from {{ source('raw', 'fares') }}
