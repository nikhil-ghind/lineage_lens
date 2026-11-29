select
    o.order_id,
    o.customer_id,
    o.product_id,
    o.order_date,
    o.status,
    o.quantity,
    p.category,
    o.quantity * p.unit_price as order_amount,
    coalesce(op.paid_amount, 0) as paid_amount
from {{ ref('stg_orders') }} as o
left join {{ ref('stg_products') }} as p on o.product_id = p.product_id
left join {{ ref('int_order_payments') }} as op on o.order_id = op.order_id
