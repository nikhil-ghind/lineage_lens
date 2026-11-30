---
id: cc-shop-null_spike-001
incident_id: shop-null_spike-001
pipeline: shop
fault_type: null_spike
root_cause_component: source.shop.raw.orders
---
Observed: the day-2 run raised a failing dbt test on `model.shop.fct_orders`. Cause (null_spike, root `source.shop.raw.orders`): 30% of the day-2 raw.orders rows arrive with a NULL customer_id. It propagated along source.shop.raw.orders -> model.shop.stg_orders -> model.shop.int_orders_enriched -> model.shop.fct_orders. Fix: re-deliver day-2 raw.orders with customer_id populated; after that, day 2 re-ran cleanly.
