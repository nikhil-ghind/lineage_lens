---
id: cc-shop-join_fanout-002
incident_id: shop-join_fanout-002
pipeline: shop
fault_type: join_fanout
root_cause_component: source.shop.raw.products
---
Observed: the day-2 run raised a failing dbt test on `model.shop.stg_products`. Cause (join_fanout, root `source.shop.raw.products`): The day-2 raw.products batch contains duplicate primary keys, so joins to it fan out. It propagated along source.shop.raw.products -> model.shop.stg_products. Fix: deduplicate day-2 raw.products on its key and reload; after that, day 2 re-ran cleanly.
