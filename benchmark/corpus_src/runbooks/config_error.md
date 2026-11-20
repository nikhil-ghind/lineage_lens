---
doc_id: runbook-config-error
title: Runbook: orchestrator or ingestion configuration error
---
Configuration lives outside the dbt lineage graph, so lineage alone will never surface it. Suspect it when the data looks fine but the run still fails, or when the symptom matches a late partition but the data for the day is present in the source system.

Checks:
- Diff the DAG run configuration against the last successful run.
- Read the orchestrator log for the resolved run date and the list of tables loaded. A run date one day ahead of the data, or a table missing from the load list, explains a failing partition check.
- Query the warehouse: if the expected day's rows are present but the run asked for a later day, the data is fine and the configuration is wrong. If a raw table still holds only the previous day's data while related tables are current, check whether it was loaded at all.

Fix: restore the configuration value and rerun. Review configuration changes like code changes.
