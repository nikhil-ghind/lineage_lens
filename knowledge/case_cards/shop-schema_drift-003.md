---
id: cc-shop-schema_drift-003
incident_id: shop-schema_drift-003
pipeline: shop
fault_type: schema_drift
root_cause_component: source.shop.raw.payments
---
Observed: the day-2 run raised a dbt error on `model.shop.stg_payments`. Cause (schema_drift, root `source.shop.raw.payments`): From day 2 the upstream system stops sending column method in raw.payments. It propagated along source.shop.raw.payments -> model.shop.stg_payments. Fix: restore column method in raw.payments and reload the day-2 batch; after that, day 2 re-ran cleanly.
