---
id: cc-shop-join_fanout-001
incident_id: shop-join_fanout-001
pipeline: shop
fault_type: join_fanout
root_cause_component: source.shop.raw.customers
---
Observed: the day-2 run raised a failing dbt test on `model.shop.stg_customers`. Cause (join_fanout, root `source.shop.raw.customers`): The day-2 raw.customers batch contains duplicate primary keys, so joins to it fan out. It propagated along source.shop.raw.customers -> model.shop.stg_customers. Fix: deduplicate day-2 raw.customers on its key and reload; after that, day 2 re-ran cleanly.
