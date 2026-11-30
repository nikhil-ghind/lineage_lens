---
id: rb-incorrect_join_type
title: Incorrect join type in a model
fault_types: [incorrect_join_type]
---
**Symptoms.** A model's SQL was edited so that a LEFT JOIN became an INNER JOIN (or the
reverse), silently dropping or adding rows. No dbt error is raised. The alert is usually
a `row_count` monitor on the edited model or a mart below it, showing a drop well beyond
normal day-to-day variation.

**Confirm.** Call `get_failed_run`: models succeed and only a monitor fails. Run
`run_readonly_sql` with `row_count_by_day` on the alerted model and on each of its
upstream inputs (found with `query_lineage`): the inputs have stable counts while the
model's count drops. Call `inspect_schema_config_diff` to see the SQL diff between
snapshots and read the change log; the join keyword change is the signature. Use
`retrieve_runbook_or_incident` to find similar past join regressions.

**Usual root component.** The **model** whose SQL join was changed.

**Rule out.** Upstream data loss (a late partition or timeout would reduce an input's
count too); a null spike in the join key (inner joins drop NULL keys, so check `null_rate`
on the key); a harmless documentation change in the change log.

**Next action.** Revert the join change in the model, add a row-count or relationship
test that would catch it, and rebuild the model and its dependents.
