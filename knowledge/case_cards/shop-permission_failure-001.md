---
id: cc-shop-permission_failure-001
incident_id: shop-permission_failure-001
pipeline: shop
fault_type: permission_failure
root_cause_component: task.shop.extract_payments
---
Observed: the day-2 run raised a freshness monitor failure on `source.shop.raw.payments`. Cause (permission_failure, root `task.shop.extract_payments`): The extractor got HTTP 403 Forbidden reading payments on day 2 (the service account lost read access), so raw.payments received no day-2 rows. It propagated along task.shop.extract_payments -> source.shop.raw.payments. Fix: a data_patch fix; after that, day 2 re-ran cleanly.
