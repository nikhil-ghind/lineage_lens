---
id: cc-shop-schema_drift-001
incident_id: shop-schema_drift-001
pipeline: shop
fault_type: schema_drift
root_cause_component: source.shop.raw.orders
---
Observed: the day-2 run raised a dbt error on `model.shop.stg_orders`. Cause (schema_drift, root `source.shop.raw.orders`): From day 2 the upstream system stops sending column quantity in raw.orders. It propagated along source.shop.raw.orders -> model.shop.stg_orders. Fix: restore column quantity in raw.orders and reload the day-2 batch; after that, day 2 re-ran cleanly.
