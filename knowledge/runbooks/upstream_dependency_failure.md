---
id: rb-upstream_dependency_failure
title: Upstream dependency failure
fault_types: [upstream_dependency_failure]
---
**Symptoms.** A model several hops upstream failed at runtime, so dbt skipped everything
downstream of it. The alert is often far from the cause: a `freshness` monitor on a
dashboard or exposure whose inputs were not refreshed.

**Confirm.** Call `get_failed_run` and look past the alerted node: find nodes with status
`error` and the chain of `skipped` nodes below them. Use `query_lineage` upstream from
the alerted node to list its ancestors, and pick the furthest-upstream ancestor with an
error. `search_task_logs` for that model's runtime error message. Call
`inspect_schema_config_diff` to see whether the model's SQL changed in the change log.
`run_readonly_sql` with `freshness` on intermediate models confirms they stopped updating.

**Usual root component.** The **model** that raised the runtime error.

**Rule out.** The alerted dashboard itself (it only reflects stale inputs); skipped
models in between (they did not fail on their own); upstream sources and extract tasks
whose logs and day-2 row counts are normal.

**Next action.** Fix or revert the failing model, re-run it, then run all skipped
downstream models so the dashboard refreshes.
