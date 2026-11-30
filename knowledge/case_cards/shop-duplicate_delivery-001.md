---
id: cc-shop-duplicate_delivery-001
incident_id: shop-duplicate_delivery-001
pipeline: shop
fault_type: duplicate_delivery
root_cause_component: task.shop.extract_orders
---
Observed: the day-2 run raised a failing dbt test on `model.shop.stg_orders`. Cause (duplicate_delivery, root `task.shop.extract_orders`): The extract task for orders loads the day-2 batch twice, so raw.orders holds duplicate rows for day 2. It propagated along task.shop.extract_orders -> source.shop.raw.orders -> model.shop.stg_orders. Fix: delete the duplicated day-2 rows from raw.orders and make the orders load idempotent; after that, day 2 re-ran cleanly.
