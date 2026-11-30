---
id: cc-shop-schema_drift-002
incident_id: shop-schema_drift-002
pipeline: shop
fault_type: schema_drift
root_cause_component: source.shop.raw.customers
---
Observed: the day-2 run raised a dbt error on `model.shop.stg_customers`. Cause (schema_drift, root `source.shop.raw.customers`): From day 2 the upstream system stops sending column region in raw.customers. It propagated along source.shop.raw.customers -> model.shop.stg_customers. Fix: restore column region in raw.customers and reload the day-2 batch; after that, day 2 re-ran cleanly.
