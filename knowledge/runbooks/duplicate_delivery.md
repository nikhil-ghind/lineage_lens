---
id: rb-duplicate_delivery
title: Duplicate batch delivery
fault_types: [duplicate_delivery]
---
**Symptoms.** The same day's batch was loaded twice into a raw table. The alert is usually
a `test_failure` on a `unique` test of a primary key downstream, or a `row_count` monitor
reporting roughly double the previous day's volume.

**Confirm.** Call `get_failed_run` to find the failing unique test and the node it is
attached to. Run `run_readonly_sql` with `row_count_by_day` on the raw table: the latest
day is about 2x the baseline. Then use `duplicate_keys` on the table's key column: many
keys appear exactly twice, and `sample_rows` shows identical rows. Call
`search_task_logs` for the extract task: look for two load entries for the same date.
Use `query_lineage` to connect the extract task, through the source, to the alerted model.

**Usual root component.** The **extract task** that delivered the batch twice.

**Rule out.** Join fan-out (duplicates created by a join to a dimension with repeated keys;
there the raw fact table has no duplicates); a model edit changing a join or grain in the
change log; other raw tables whose counts are unchanged.

**Next action.** Remove the duplicate load (deduplicate by key and load timestamp), make
the extract idempotent for a given date, and re-run downstream models.
