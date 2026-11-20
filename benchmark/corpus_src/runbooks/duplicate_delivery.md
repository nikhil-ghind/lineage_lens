---
doc_id: runbook-duplicate-delivery
title: Runbook: duplicate delivery of a source slice
---
Symptoms: a unique test fails on a staging model, or, if the staging model has no unique test, on the first intermediate or mart model that should have one row per key. Sums downstream are inflated.

Checks:
- Count repeated keys in the raw table.
- Look at when the repeated rows are dated. If all duplicates belong to one day or one load, the slice was delivered twice. Duplicates spread over history point to a long-standing key problem instead.
- Compare the raw row count in the ingest log with the last successful run; an unexpected jump of exactly one day's volume is typical.
- Confirm that no model SQL changed. A new join can also multiply rows (see the join fan-out runbook), but then the raw table has unique keys.

Fix: make the staging model idempotent by keeping one row per key (for example with qualify row_number() over (partition by key order by load time) = 1), and ask the source team why the slice was resent.
