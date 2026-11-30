---
id: rb-permission_failure
title: Extract permission failure (HTTP 403)
fault_types: [permission_failure]
---
**Symptoms.** The extractor was denied access to an upstream system for one raw table
and skipped it. The alert is usually a `freshness` monitor on the raw source or a
downstream model, because no new rows arrived for the incident day.

**Confirm.** Call `search_task_logs` for the extract tasks with "403", "forbidden" or
"permission": the root extract logs an access-denied error and loads nothing. Run
`run_readonly_sql` with `freshness` and `row_count_by_day` on the raw table: the latest
day is missing. Use `query_lineage` from the alerted node upstream to the extract task
that produces the source. `get_failed_run` shows whether dbt itself succeeded on stale
data. `inspect_schema_config_diff` can show whether extract credentials or config changed.

**Usual root component.** The **extract task** that received the permission error.

**Rule out.** A late partition (no error is logged, the data simply is not there); an API
timeout (logs timeouts and partial loads, not 403); other extract tasks that ran
normally; a harmless distractor change in the change log.

**Next action.** Restore the extractor's credentials or access grant, re-run the extract
for the missed date, and re-run downstream models.
