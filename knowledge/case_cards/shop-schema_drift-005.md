---
id: cc-shop-schema_drift-005
incident_id: shop-schema_drift-005
pipeline: shop
fault_type: schema_drift
root_cause_component: source.shop.raw.products
---
Observed: the day-2 run raised a dbt error on `model.shop.stg_products`. Cause (schema_drift, root `source.shop.raw.products`): From day 2 the upstream system renames column category to product_category in raw.products. It propagated along source.shop.raw.products -> model.shop.stg_products. Fix: rename product_category back to category in raw.products (or map it in the staging model) and reload day 2; after that, day 2 re-ran cleanly.
