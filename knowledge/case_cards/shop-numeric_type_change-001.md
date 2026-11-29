---
id: cc-shop-numeric_type_change-001
incident_id: shop-numeric_type_change-001
pipeline: shop
fault_type: numeric_type_change
root_cause_component: source.shop.raw.payments
---
Observed: the day-2 run raised a failing dbt test on `model.shop.stg_payments`. Cause (numeric_type_change, root `source.shop.raw.payments`): From day 2 column amount in raw.payments arrives as VARCHAR text formatted like '{:.2f} USD' instead of a number. It propagated along source.shop.raw.payments -> model.shop.stg_payments. Fix: reload day-2 raw.payments with amount as a plain numeric value; after that, day 2 re-ran cleanly.
