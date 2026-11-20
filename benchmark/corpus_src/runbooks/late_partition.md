---
doc_id: runbook-late-partition
title: Runbook: late or missing partition
---
Symptoms: a freshness or partition check fails for the run date; or a reconciliation fails because rows for the run date exist in one table but not in a related one (child rows whose parent rows are missing, or parent rows with no matching child rows).

Checks:
- Find the latest date in each candidate raw table. The late table stops one day short.
- Look for orphans: related tables that did land for the run date reference keys missing from the late table. This proves there was activity that day and the data simply has not arrived.
- Confirm the table was actually reloaded in this run (ingest log) and that the ingest configuration did not change. A table dropped from the ingest list looks exactly like a late partition.
- Confirm the run date passed to dbt is the expected one. A wrong run date offset also makes the partition check fail while the data is fine.

Fix: wait for or backfill the late partition, then rerun. If lateness is recurring, add a sensor that waits for the partition before the build starts.
