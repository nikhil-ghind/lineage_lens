---
id: cc-shop-upstream_dependency_failure-001
incident_id: shop-upstream_dependency_failure-001
pipeline: shop
fault_type: upstream_dependency_failure
root_cause_component: model.shop.int_orders_enriched
---
Observed: the day-2 run raised a freshness monitor failure on `exposure.shop.revenue_dashboard`. Cause (upstream_dependency_failure, root `model.shop.int_orders_enriched`): A change to models/intermediate/int_orders_enriched.sql materialized int_orders_enriched as a table and added `cast(o.status as integer) as status_code`. The cast fails at runtime on day 2, so int_orders_enriched errors, dbt skips its downstream models, and revenue_dashboard is not refreshed. It propagated along model.shop.int_orders_enriched -> model.shop.mart_daily_revenue -> exposure.shop.revenue_dashboard. Fix: a file_patch fix; after that, day 2 re-ran cleanly.
