with payments as (
    select order_id, sum(amount) as total_amount
    from {{ ref('stg_payments') }}
    group by order_id
)

select
    o.order_id,
    o.customer_id,
    c.customer_name,
    o.order_date,
    o.status,
    coalesce(p.total_amount, 0) as total_amount
from {{ ref('stg_orders') }} as o
left join {{ ref('stg_customers') }} as c on o.customer_id = c.customer_id
left join payments as p on o.order_id = p.order_id
