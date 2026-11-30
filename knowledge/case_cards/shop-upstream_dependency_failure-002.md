---
id: cc-shop-upstream_dependency_failure-002
incident_id: shop-upstream_dependency_failure-002
pipeline: shop
fault_type: upstream_dependency_failure
root_cause_component: model.shop.int_orders_enriched
---
Observed: the day-2 run raised a freshness monitor failure on `exposure.shop.customer_dashboard`. Cause (upstream_dependency_failure, root `model.shop.int_orders_enriched`): A change to models/intermediate/int_orders_enriched.sql materialized int_orders_enriched as a table and added `cast(p.category as integer) as category_code`. The cast fails at runtime on day 2, so int_orders_enriched errors, dbt skips its downstream models, and customer_dashboard is not refreshed. It propagated along model.shop.int_orders_enriched -> model.shop.fct_orders -> exposure.shop.customer_dashboard. Fix: a file_patch fix; after that, day 2 re-ran cleanly.
