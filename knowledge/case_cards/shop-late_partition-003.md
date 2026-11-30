---
id: cc-shop-late_partition-003
incident_id: shop-late_partition-003
pipeline: shop
fault_type: late_partition
root_cause_component: task.shop.extract_customers
---
Observed: the day-2 run raised a freshness monitor failure on `source.shop.raw.customers`. Cause (late_partition, root `task.shop.extract_customers`): The day-2 partition of customers was not present at the source when the extract ran, so raw.customers received no rows for 2026-03-02 (no error logged). It propagated along task.shop.extract_customers -> source.shop.raw.customers. Fix: a data_patch fix; after that, day 2 re-ran cleanly.
