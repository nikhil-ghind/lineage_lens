---
id: cc-shop-broken_source_import-003
incident_id: shop-broken_source_import-003
pipeline: shop
fault_type: broken_source_import
root_cause_component: task.shop.extract_payments
---
Observed: the day-2 run raised a row-count monitor failure on `model.shop.fct_payments`. Cause (broken_source_import, root `task.shop.extract_payments`): The day-2 payments source file was malformed; the extractor hit a parse error and loaded only 15% of the day-2 rows into raw.payments. It propagated along task.shop.extract_payments -> source.shop.raw.payments -> model.shop.stg_payments -> model.shop.fct_payments. Fix: a data_patch fix; after that, day 2 re-ran cleanly.
