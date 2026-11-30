---
id: cc-shop-permission_failure-003
incident_id: shop-permission_failure-003
pipeline: shop
fault_type: permission_failure
root_cause_component: task.shop.extract_orders
---
Observed: the day-2 run raised a freshness monitor failure on `source.shop.raw.orders`. Cause (permission_failure, root `task.shop.extract_orders`): The extractor got HTTP 403 Forbidden reading orders on day 2 (the service account lost read access), so raw.orders received no day-2 rows. It propagated along task.shop.extract_orders -> source.shop.raw.orders. Fix: a data_patch fix; after that, day 2 re-ran cleanly.
