---
id: cc-shop-stale_incremental-002
incident_id: shop-stale_incremental-002
pipeline: shop
fault_type: stale_incremental
root_cause_component: model.shop.fct_payments
---
Observed: the day-2 run raised a row-count monitor failure on `model.shop.fct_payments`. Cause (stale_incremental, root `model.shop.fct_payments`): The dbt var incremental_watermark was pinned to 2026-04-01, so the incremental model fct_payments filtered out every day-2 row and loaded nothing new. The alert fired on the root component itself. Fix: remove the incremental_watermark override so the model falls back to logical_date; after that, day 2 re-ran cleanly.
