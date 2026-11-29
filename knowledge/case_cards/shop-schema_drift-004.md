---
id: cc-shop-schema_drift-004
incident_id: shop-schema_drift-004
pipeline: shop
fault_type: schema_drift
root_cause_component: source.shop.raw.customers
---
Observed: the day-2 run raised a dbt error on `model.shop.stg_customers`. Cause (schema_drift, root `source.shop.raw.customers`): From day 2 the upstream system renames column name to customer_name in raw.customers. It propagated along source.shop.raw.customers -> model.shop.stg_customers. Fix: rename customer_name back to name in raw.customers (or map it in the staging model) and reload day 2; after that, day 2 re-ran cleanly.
