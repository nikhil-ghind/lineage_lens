---
id: cc-shop-config_error-002
incident_id: shop-config_error-002
pipeline: shop
fault_type: config_error
root_cause_component: model.shop.stg_orders
---
Observed: the day-2 run raised a row-count monitor failure on `model.shop.fct_orders`. Cause (config_error, root `model.shop.stg_orders`): The dbt var valid_order_statuses was changed from 'placed, shipped, completed, returned' to 'shipped, returned', so stg_orders, which filters on it, dropped most day-2 rows and downstream marts lost volume. It propagated along model.shop.stg_orders -> model.shop.int_orders_enriched -> model.shop.fct_orders. Fix: restore valid_order_statuses to its previous value; after that, day 2 re-ran cleanly.
