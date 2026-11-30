---
id: cc-shop-broken_source_import-001
incident_id: shop-broken_source_import-001
pipeline: shop
fault_type: broken_source_import
root_cause_component: task.shop.extract_orders
---
Observed: the day-2 run raised a row-count monitor failure on `model.shop.fct_orders`. Cause (broken_source_import, root `task.shop.extract_orders`): The day-2 orders source file was malformed; the extractor hit a parse error and loaded only 10% of the day-2 rows into raw.orders. It propagated along task.shop.extract_orders -> source.shop.raw.orders -> model.shop.stg_orders -> model.shop.int_orders_enriched -> model.shop.fct_orders. Fix: a data_patch fix; after that, day 2 re-ran cleanly.
