---
id: rb-config_error
title: Configuration error (wrong dbt var or schema)
fault_types: [config_error]
---
**Symptoms.** A dbt variable or target setting used by a model has a wrong value, so the
model errors or builds an empty or wrongly filtered result. The alert is a `dbt_error`
(for example a relation that does not exist) or a `row_count` monitor reporting an empty
or sharply smaller model.

**Confirm.** Call `get_failed_run` for the erroring model and its message, and
`search_task_logs` for the referenced relation or variable. Call
`inspect_schema_config_diff` to compare dbt vars and config between the day-1 and day-2
snapshots: a changed variable that the model reads is the signature. Run
`run_readonly_sql` with `row_count_by_day` on the model and its inputs (via
`query_lineage`): inputs are healthy while the model is empty. Use
`retrieve_runbook_or_incident` for similar past config incidents.

**Usual root component.** The **model** that reads the misconfigured variable.

**Rule out.** A stale incremental watermark (a specific incremental filter variable rather
than a general setting); schema drift in a source (check the column snapshots); a
harmless documentation change in the change log.

**Next action.** Restore the correct variable or target value, rebuild the model and its
dependents, and add a test that fails on an empty result.
