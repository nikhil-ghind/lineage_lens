---
id: cc-shop-incorrect_join_type-001
incident_id: shop-incorrect_join_type-001
pipeline: shop
fault_type: incorrect_join_type
root_cause_component: model.shop.int_orders_enriched
---
Observed: the day-2 run raised a row-count monitor failure on `model.shop.fct_orders`. Cause (incorrect_join_type, root `model.shop.int_orders_enriched`): A change to models/intermediate/int_orders_enriched.sql turned `left join {{ ref('int_order_payments') }} as op on o.order_id = op.order_id` into `inner join {{ ref('int_order_payments') }} as op on o.order_id = op.order_id`. Day-2 rows with no match on the right side are now dropped, so downstream row counts fall. It propagated along model.shop.int_orders_enriched -> model.shop.fct_orders. Fix: a file_patch fix; after that, day 2 re-ran cleanly.
