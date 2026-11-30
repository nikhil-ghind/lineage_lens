---
id: rb-stale_incremental
title: Stale incremental state (wrong watermark)
fault_types: [stale_incremental]
---
**Symptoms.** An incremental model ran successfully but did not pick up the new day's
rows, because its watermark variable or filter points at the wrong date. The alert is
usually a `row_count` monitor (few or zero new rows) or a `freshness` monitor on the
incremental model or a mart below it.

**Confirm.** Call `get_failed_run`: the incremental model succeeds but reports few rows
affected. Run `run_readonly_sql` with `row_count_by_day` and `freshness` on the raw source
and on the model: the raw data for the incident day is present, but the model's newest
day lags behind. Call `inspect_schema_config_diff` to compare dbt vars between snapshots;
a changed watermark or lookback variable is the signature. `search_task_logs` for the
model shows the incremental filter being applied.

**Usual root component.** The **model** whose incremental logic or watermark is wrong.

**Rule out.** A late partition or extract failure (in those cases the raw table itself is
missing the day's rows); a join change that drops rows (check the SQL diff); a harmless
distractor change in the change log.

**Next action.** Correct the watermark variable, run the model with a full refresh or a
targeted backfill for the missed dates, and add a freshness check on the model.
