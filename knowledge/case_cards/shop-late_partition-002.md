---
id: cc-shop-late_partition-002
incident_id: shop-late_partition-002
pipeline: shop
fault_type: late_partition
root_cause_component: task.shop.extract_payments
---
Observed: the day-2 run raised a freshness monitor failure on `source.shop.raw.payments`. Cause (late_partition, root `task.shop.extract_payments`): The day-2 partition of payments was not present at the source when the extract ran, so raw.payments received no rows for 2026-03-02 (no error logged). It propagated along task.shop.extract_payments -> source.shop.raw.payments. Fix: a data_patch fix; after that, day 2 re-ran cleanly.
