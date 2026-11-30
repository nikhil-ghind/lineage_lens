select
    order_date,
    count(*) as order_count,
    sum(quantity) as units_sold,
    sum(order_amount) as gross_revenue,
    sum(paid_amount) as paid_revenue,
    '{{ var("currency") }}' as currency
from {{ ref('int_orders_enriched') }}
group by order_date
