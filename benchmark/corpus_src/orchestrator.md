---
doc_id: doc-orchestrator-run-config
title: Orchestrator: daily DAG run configuration reference
---
Each pipeline runs as a daily DAG scheduled at 02:00 UTC. The run configuration has these settings:

- run_date_offset_days: the logical run date is the scheduled date plus this offset. The standard value is -1: the 02:00 run on day D processes day D-1, whose data has fully landed. The resolved run date is printed in the orchestrator log and passed to dbt as the run_date variable, which the partition checks use.
- ingest_tables: "all" reloads every landed extract into the raw schema. An explicit list reloads only those tables; any table not listed keeps whatever the warehouse already held from earlier runs, without an error.
- landing_dir: where the extracts are picked up.
- dbt_command and dbt_target: the dbt invocation.
- retries and owner: operational settings.

The orchestrator log records the resolved run date, one "loaded table=raw.<name> rows=<n>" line per table loaded, and the state of each task. Configuration changes are not part of dbt lineage; compare the run configuration with the last successful run to see them.
