---
id: cc-shop-upstream_dependency_failure-003
incident_id: shop-upstream_dependency_failure-003
pipeline: shop
fault_type: upstream_dependency_failure
root_cause_component: model.shop.int_order_payments
---
Observed: the day-2 run raised a freshness monitor failure on `exposure.shop.revenue_dashboard`. Cause (upstream_dependency_failure, root `model.shop.int_order_payments`): A change to models/intermediate/int_order_payments.sql materialized int_order_payments as a table and added `max(cast(method as integer)) as method_code`. The cast fails at runtime on day 2, so int_order_payments errors, dbt skips its downstream models, and revenue_dashboard is not refreshed. It propagated along model.shop.int_order_payments -> model.shop.int_orders_enriched -> model.shop.mart_daily_revenue -> exposure.shop.revenue_dashboard. Fix: a file_patch fix; after that, day 2 re-ran cleanly.
