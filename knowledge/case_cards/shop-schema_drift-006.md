---
id: cc-shop-schema_drift-006
incident_id: shop-schema_drift-006
pipeline: shop
fault_type: schema_drift
root_cause_component: source.shop.raw.payments
---
Observed: the day-2 run raised a dbt error on `model.shop.stg_payments`. Cause (schema_drift, root `source.shop.raw.payments`): From day 2 the upstream system renames column payment_date to paid_at in raw.payments. It propagated along source.shop.raw.payments -> model.shop.stg_payments. Fix: rename paid_at back to payment_date in raw.payments (or map it in the staging model) and reload day 2; after that, day 2 re-ran cleanly.
