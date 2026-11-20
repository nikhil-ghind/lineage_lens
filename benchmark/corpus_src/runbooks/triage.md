---
doc_id: runbook-triage
title: Runbook: triaging a failed daily dbt run
---
Start from the failed run, not from the dashboard. List every node that errored or failed and every node that was skipped. Skipped nodes are not causes; they are downstream of a failure.

1. Confirm the symptom. Read the exact error or the failing test and how many rows it returned.
2. Separate model errors from test failures. A model error (binder error, conversion error, missing table) means the SQL could not run. A test failure means the SQL ran but the data broke an expectation.
3. Walk lineage upstream from the failing node. Every upstream source and model is a candidate. Note the hop distance: problems usually originate in sources or recently changed models.
4. Compare with the last successful run: raw schema and row counts, model SQL, and orchestrator configuration. Anything that changed is a strong candidate.
5. Check the data directly with read-only queries: freshness (max date), row counts per day, duplicate keys, null rates, orphan keys between related tables.
6. Before concluding, test at least one alternative explanation. Several different faults produce the same failing test.
7. Tie every claim to a reproducible observation. If the evidence does not close, say so instead of guessing.

Problems outside the lineage graph are real: orchestrator configuration, ingestion settings, credentials and upstream outages do not appear as dbt nodes but can break a run.
