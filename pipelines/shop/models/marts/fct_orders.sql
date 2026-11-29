select
    o.order_id,
    o.customer_id,
    c.customer_name,
    c.region,
    o.product_id,
    o.category,
    o.order_date,
    o.status,
    o.quantity,
    o.order_amount,
    o.paid_amount
from {{ ref('int_orders_enriched') }} as o
left join {{ ref('dim_customers') }} as c on o.customer_id = c.customer_id
