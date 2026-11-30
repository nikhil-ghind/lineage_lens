---
id: rb-late_partition
title: Missing or late partition
fault_types: [late_partition]
---
**Symptoms.** The incident day's batch for one raw table never arrived, but nothing
errored. The usual alert is a `freshness` monitor (the newest load timestamp is older than
the threshold), sometimes a `row_count` drop on a downstream model. The dbt run itself
often succeeds.

**Confirm.** Call `get_failed_run` to see that all models passed and only a monitor
failed. Run `run_readonly_sql` with `row_count_by_day` and `freshness` on the raw table:
the latest day has zero rows and the maximum load time is from the previous day.
Call `search_task_logs` for the matching extract task: a late or skipped partition
typically logs a normal start and finish with zero rows and **no** error line.
Use `query_lineage` upstream from the alerted node to reach the extract task that
produces the source.

**Usual root component.** The **extract task** for the table whose partition is missing.

**Rule out.** A permission failure or API timeout (those log an explicit 403 or timeout
error); a stale incremental watermark (raw data is present but the model skipped it);
other raw tables on the same path whose day-2 counts look normal.

**Next action.** Re-trigger the extract for the missing date, or wait for the upstream
delivery, then backfill the partition and re-run downstream models.
