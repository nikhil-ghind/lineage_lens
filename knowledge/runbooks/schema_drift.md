---
id: rb-schema_drift
title: Source schema drift (dropped or renamed column)
fault_types: [schema_drift]
---
**Symptoms.** A column that downstream models select has disappeared from a raw table or
been renamed. The alert is usually a `dbt_error`: a staging model fails to compile or run
with a "column not found" / binder error, and every model below it is skipped.

**Confirm.** Call `get_failed_run` to find the first erroring model and its message, then
`search_task_logs` for the missing column name. Call `inspect_schema_config_diff` to
compare the day-1 and day-2 column snapshots of the raw table: a removed column, or a
removed column plus a new one with a similar name, is the signature. Use `query_lineage`
upstream from the failing model to find which source feeds it, and `run_readonly_sql`
with `sample_rows` on the source to see the new column set.

**Usual root component.** The **source** node of the raw table whose schema changed.

**Rule out.** A model SQL edit in the change log that references a wrong column name
(that is a model fault, not drift); a config error pointing at the wrong schema; other
sources feeding the same model whose schemas did not change in the diff.

**Next action.** Contact the source owner to restore the column, or update the staging
model to map the new column name, then re-run the affected models.
