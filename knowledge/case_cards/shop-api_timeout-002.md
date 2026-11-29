---
id: cc-shop-api_timeout-002
incident_id: shop-api_timeout-002
pipeline: shop
fault_type: api_timeout
root_cause_component: task.shop.extract_payments
---
Observed: the day-2 run raised a row-count monitor failure on `model.shop.fct_payments`. Cause (api_timeout, root `task.shop.extract_payments`): The payments extract hit repeated read timeouts on day 2 and loaded only 50% of the day-2 rows into raw.payments. It propagated along task.shop.extract_payments -> source.shop.raw.payments -> model.shop.stg_payments -> model.shop.fct_payments. Fix: a data_patch fix; after that, day 2 re-ran cleanly.
