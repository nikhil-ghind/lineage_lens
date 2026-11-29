---
id: cc-shop-duplicate_delivery-002
incident_id: shop-duplicate_delivery-002
pipeline: shop
fault_type: duplicate_delivery
root_cause_component: task.shop.extract_payments
---
Observed: the day-2 run raised a failing dbt test on `model.shop.stg_payments`. Cause (duplicate_delivery, root `task.shop.extract_payments`): The extract task for payments loads the day-2 batch twice, so raw.payments holds duplicate rows for day 2. It propagated along task.shop.extract_payments -> source.shop.raw.payments -> model.shop.stg_payments. Fix: delete the duplicated day-2 rows from raw.payments and make the payments load idempotent; after that, day 2 re-ran cleanly.
