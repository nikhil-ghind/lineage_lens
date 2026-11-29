---
id: rb-broken_source_import
title: Broken source import (malformed file)
fault_types: [broken_source_import]
---
**Symptoms.** The extractor received a malformed file for one raw table, logged a parse
error, and loaded zero or only some of the rows. The alert is usually a `row_count` drop
on a downstream model or a `test_failure` on a `not_null` test when truncated rows load
with missing fields.

**Confirm.** Call `search_task_logs` for the extract tasks with terms like "parse",
"malformed" or "unexpected": the root extract logs an error and a reduced row count.
Run `run_readonly_sql` with `row_count_by_day` on the raw table to see the drop against
the previous day, and `null_rate` or `sample_rows` to spot truncated records. Use
`query_lineage` to link the extract task, through its source, to the alerted model, and
`get_failed_run` to see which tests or monitors failed.

**Usual root component.** The **extract task** that imported the malformed file.

**Rule out.** An API timeout (logs a timeout, not a parse error); a null spike delivered
cleanly by the source (no extract error at all); schema drift (the column set changes in
`inspect_schema_config_diff` instead of rows going missing).

**Next action.** Obtain a corrected file from the provider, re-run the extract for that
date, and add validation that fails the extract loudly on parse errors.
