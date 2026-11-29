---
id: rb-api_timeout
title: Extract API timeout (partial load)
fault_types: [api_timeout]
---
**Symptoms.** The extractor's API calls for one raw table timed out after retries, so
only part of the day's data was loaded. The alert is usually a `row_count` monitor on a
downstream model showing a drop larger than the allowed threshold.

**Confirm.** Call `search_task_logs` for the extract tasks with "timeout" or "retries":
the root extract logs repeated timeouts and a lower loaded row count than usual. Run
`run_readonly_sql` with `row_count_by_day` on the raw table: the incident day has a
fraction of the baseline. `freshness` may still look fine because some rows arrived.
Use `query_lineage` to connect the extract task, through the source, to the alerted
model, and `get_failed_run` to see the failing monitor.

**Usual root component.** The **extract task** whose API calls timed out.

**Rule out.** A broken source import (logs a parse error, not timeouts); an incorrect
join type (the raw table count is normal, only the model drops); a stale incremental
watermark (raw rows are present but not picked up); other raw tables with normal counts.

**Next action.** Re-run the extract for the affected date once the upstream API is
healthy, consider longer timeouts or pagination, and re-run downstream models.
