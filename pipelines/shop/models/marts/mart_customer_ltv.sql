select
    c.customer_id,
    c.customer_name,
    c.region,
    count(o.order_id) as order_count,
    coalesce(sum(o.order_amount), 0) as lifetime_value,
    min(o.order_date) as first_order_date
from {{ ref('dim_customers') }} as c
left join {{ ref('fct_orders') }} as o on c.customer_id = o.customer_id
group by c.customer_id, c.customer_name, c.region
