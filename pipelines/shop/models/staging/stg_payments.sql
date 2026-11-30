select
    payment_id,
    order_id,
    cast(payment_date as date) as payment_date,
    cast(amount as decimal(10, 2)) as amount,
    method
from {{ source('raw', 'payments') }}
