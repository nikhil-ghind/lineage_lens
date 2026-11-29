---
id: rb-numeric_type_change
title: Numeric type or unit change
fault_types: [numeric_type_change]
---
**Symptoms.** A numeric column in a raw table changed type (for example to text) or
changed units (for example values scaled by 100). The alert is a `dbt_error` with a cast
or conversion error in a staging model, or a `test_failure` on an accepted-range test
when the values silently changed scale.

**Confirm.** Call `get_failed_run` for the error or failing test, then `search_task_logs`
for "cast" or "conversion". Call `inspect_schema_config_diff`: a retyped column shows the
same name with a different data type between the day-1 and day-2 snapshots. For a unit
change the type is unchanged, so run `run_readonly_sql` with `sample_rows` and
`distinct_values` on the column to compare magnitudes across days. Use `query_lineage`
to trace the column from the source to the alerted model.

**Usual root component.** The **source** node of the raw table whose column changed.

**Rule out.** A model edit that altered a calculation (check the change log for SQL
changes); a config variable that scales values; other sources whose column types are
unchanged in the schema diff.

**Next action.** Ask the source owner to restore the original type and units, or add an
explicit cast or conversion in the staging model, then re-run downstream models.
