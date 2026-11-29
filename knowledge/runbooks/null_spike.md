---
id: rb-null_spike
title: Null-rate spike in a key column
fault_types: [null_spike]
---
**Symptoms.** A large share of one column in a raw table is suddenly NULL. The alert is
usually a `test_failure` on a `not_null` or `relationships` test of a downstream model,
or a `row_count` drop when an inner join or filter discards the NULL rows.

**Confirm.** Call `get_failed_run` to get the failing test, its attached node and the
number of failing rows. Use `query_lineage` upstream from that node to list the models
and sources the column flows through. Run `run_readonly_sql` with `null_rate` (grouped by
day) on the column in each candidate raw table: the root shows a near-zero rate on day 1
and a high rate on the incident day. `sample_rows` shows what the affected rows look like.
Check `inspect_schema_config_diff` to confirm the schema itself did not change.

**Usual root component.** The **source** node of the raw table whose column became NULL.

**Rule out.** Other sources joined into the same model (their null rate for the joining
key should be flat); a model SQL change that nulls the column (check the change log);
schema drift where the column was dropped rather than emptied.

**Next action.** Ask the source owner to re-deliver the batch with the column populated,
or quarantine the NULL rows, then re-run the pipeline.
