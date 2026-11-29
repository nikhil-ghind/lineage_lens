select
    order_id,
    customer_id,
    cast(order_date as date) as order_date,
    status
from {{ source('raw', 'orders') }}
where status in ({{ "'" ~ var('valid_order_statuses') | join("', '") ~ "'" }})
