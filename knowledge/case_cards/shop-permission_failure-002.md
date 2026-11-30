---
id: cc-shop-permission_failure-002
incident_id: shop-permission_failure-002
pipeline: shop
fault_type: permission_failure
root_cause_component: task.shop.extract_products
---
Observed: the day-2 run raised a freshness monitor failure on `source.shop.raw.products`. Cause (permission_failure, root `task.shop.extract_products`): The extractor got HTTP 403 Forbidden reading products on day 2 (the service account lost read access), so raw.products received no day-2 rows. It propagated along task.shop.extract_products -> source.shop.raw.products. Fix: a data_patch fix; after that, day 2 re-ran cleanly.
