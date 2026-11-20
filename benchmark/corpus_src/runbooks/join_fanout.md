---
doc_id: runbook-join-fanout
title: Runbook: unintended join fan-out or grain change
---
Symptoms: a unique or grain test fails on an intermediate or mart model (more than one row per key), and totals downstream are inflated. Often appears right after a deploy.

Checks:
- Diff the model SQL against the last successful run. Typical culprits: a column added to a group by, a new join to a table that has many rows per join key, a join key changed to a coarser one.
- Count rows per key in the failing model to confirm the multiplication.
- Check that the model's inputs still have unique keys. If they do, the duplication is created inside the changed model, not delivered by a source.

Alternatives to rule out: duplicate delivery of a source slice (the raw table would have repeated keys), a schema change.

Fix: revert the change, or move the new breakdown into its own model at the right grain. Add a unique test at the grain of every model that other models join to.
