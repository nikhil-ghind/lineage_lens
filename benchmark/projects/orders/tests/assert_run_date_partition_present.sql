-- The partition for the scheduled run date must have landed.
select max(order_date) as latest_partition
from {{ ref('stg_orders') }}
having max(order_date) < cast('{{ var("run_date") }}' as date)
    or max(order_date) is null
