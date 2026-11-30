---
id: rb-join_fanout
title: Unintended join fan-out
fault_types: [join_fanout]
---
**Symptoms.** A dimension-like raw table now contains repeated keys, so every join to it
multiplies rows in the models that consume it. The alert is usually a `test_failure` on a
`unique` test of a downstream mart, or a `row_count` jump on that mart while the fact
input is unchanged.

**Confirm.** Call `get_failed_run` to find the failing unique test and its attached model.
Use `query_lineage` upstream to list every input joined into that model. Run
`run_readonly_sql` with `duplicate_keys` on each input's key column: the root has
duplicate keys only on the incident day. Compare with `row_count_by_day` on the fact
input, which stays flat. `sample_rows` on the duplicated keys shows near-identical
dimension rows.

**Usual root component.** The **source** node of the raw table that gained duplicate keys.

**Rule out.** A duplicate batch delivery of the fact table (there the fact table itself
doubles); a model edit that changed join keys or grain (check the SQL diff in
`inspect_schema_config_diff`); other joined inputs whose keys remain unique.

**Next action.** Deduplicate the dimension source (keep the latest record per key), add a
`unique` test on that source key, and rebuild the affected marts.
