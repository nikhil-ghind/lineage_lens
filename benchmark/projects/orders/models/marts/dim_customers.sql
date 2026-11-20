select
    c.customer_id,
    c.email,
    c.country,
    c.created_at,
    count(f.order_id) as n_orders,
    coalesce(sum(f.order_total), 0) as lifetime_value
from {{ ref('stg_customers') }} as c
left join {{ ref('fct_orders') }} as f
    on c.customer_id = f.customer_id
group by c.customer_id, c.email, c.country, c.created_at
