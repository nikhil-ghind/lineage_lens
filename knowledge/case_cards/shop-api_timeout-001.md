---
id: cc-shop-api_timeout-001
incident_id: shop-api_timeout-001
pipeline: shop
fault_type: api_timeout
root_cause_component: task.shop.extract_orders
---
Observed: the day-2 run raised a row-count monitor failure on `model.shop.fct_orders`. Cause (api_timeout, root `task.shop.extract_orders`): The orders extract hit repeated read timeouts on day 2 and loaded only 40% of the day-2 rows into raw.orders. It propagated along task.shop.extract_orders -> source.shop.raw.orders -> model.shop.stg_orders -> model.shop.int_orders_enriched -> model.shop.fct_orders. Fix: a data_patch fix; after that, day 2 re-ran cleanly.
