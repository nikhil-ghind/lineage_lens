---
id: cc-shop-late_partition-001
incident_id: shop-late_partition-001
pipeline: shop
fault_type: late_partition
root_cause_component: task.shop.extract_orders
---
Observed: the day-2 run raised a freshness monitor failure on `source.shop.raw.orders`. Cause (late_partition, root `task.shop.extract_orders`): The day-2 partition of orders was not present at the source when the extract ran, so raw.orders received no rows for 2026-03-02 (no error logged). It propagated along task.shop.extract_orders -> source.shop.raw.orders. Fix: a data_patch fix; after that, day 2 re-ran cleanly.
