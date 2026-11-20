select
    order_date,
    count(*) as n_orders,
    sum(order_total) as revenue
from {{ ref('fct_orders') }}
where status != 'returned'
group by order_date
