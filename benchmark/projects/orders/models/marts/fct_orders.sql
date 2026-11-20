with payments as (
    select
        order_id,
        sum(amount) as amount_paid
    from {{ ref('stg_payments') }}
    group by order_id
)

select
    o.order_id,
    o.customer_id,
    o.order_date,
    o.status,
    t.n_items,
    t.order_total,
    p.amount_paid
from {{ ref('stg_orders') }} as o
left join {{ ref('int_order_totals') }} as t
    on o.order_id = t.order_id
left join payments as p
    on o.order_id = p.order_id
