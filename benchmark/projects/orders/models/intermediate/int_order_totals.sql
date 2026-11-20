select
    i.order_id,
    count(*) as n_items,
    cast(sum(i.quantity * p.unit_price) as decimal(12, 2)) as order_total
from {{ ref('stg_order_items') }} as i
left join {{ ref('stg_products') }} as p
    on i.product_id = p.product_id
group by i.order_id
