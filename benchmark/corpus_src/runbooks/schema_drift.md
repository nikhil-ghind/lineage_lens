---
doc_id: runbook-schema-drift
title: Runbook: schema drift in a source extract
---
Symptoms: a model fails to build with a binder error (column not found, cannot be referenced) or a type error (no function matches the argument types, could not convert string). Often the first model that reads the source fails, but if a staging model passes columns through with select *, the failure appears one or more hops downstream.

Checks:
- Compare the raw table columns and types with the last successful run. Look for a removed column with a similarly named added column (rename), or a column whose type changed, for example from a number to VARCHAR.
- Sample the column values: text such as units or currency symbols inside a numeric field explains a type change.
- Check whether the failing model's SQL changed since the last success. If the SQL is unchanged and the source shape changed, the source is the root cause, not the model.

Alternatives to rule out: a code change to the failing model; the source failing to load at all (the table would be missing or empty, not reshaped).

Fix: adapt the staging model to the new shape (alias the renamed column, parse and cast the changed type), and agree a schema contract with the source owner. Do not patch every downstream model.
