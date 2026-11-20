select
    order_id,
    customer_id,
    cast(order_date as date) as order_date,
    status,
    cast(_loaded_at as timestamp) as loaded_at
from {{ source('raw', 'orders') }}
