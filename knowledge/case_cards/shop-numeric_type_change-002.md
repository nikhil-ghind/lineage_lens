---
id: cc-shop-numeric_type_change-002
incident_id: shop-numeric_type_change-002
pipeline: shop
fault_type: numeric_type_change
root_cause_component: source.shop.raw.products
---
Observed: the day-2 run raised a dbt error on `model.shop.dim_products`. Cause (numeric_type_change, root `source.shop.raw.products`): From day 2 column unit_price in raw.products arrives as VARCHAR text formatted like '${:,.2f}' instead of a number. It propagated along source.shop.raw.products -> model.shop.stg_products -> model.shop.dim_products. Fix: reload day-2 raw.products with unit_price as a plain numeric value; after that, day 2 re-ran cleanly.
