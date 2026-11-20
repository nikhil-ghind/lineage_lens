-- Every order's payment must equal its computed total (within one cent).
select order_id, order_total, amount_paid
from {{ ref('fct_orders') }}
where amount_paid is null
   or abs(order_total - amount_paid) > 0.01
