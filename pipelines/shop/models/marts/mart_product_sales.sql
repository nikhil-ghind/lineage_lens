select
    p.product_id,
    p.product_name,
    p.category,
    count(o.order_id) as order_count,
    coalesce(sum(o.quantity), 0) as units_sold,
    coalesce(sum(o.order_amount), 0) as gross_revenue
from {{ ref('dim_products') }} as p
left join {{ ref('int_orders_enriched') }} as o on p.product_id = o.product_id
group by p.product_id, p.product_name, p.category
