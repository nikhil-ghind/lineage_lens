---
doc_id: runbook-null-rate-spike
title: Runbook: null rate spike in an extract
---
Symptoms: a not_null test fails on a downstream model, or a reconciliation test fails because totals no longer add up. Columns in source extracts are often untested, so the failure surfaces several hops downstream of the column that went null.

Checks:
- Trace the failing column upstream through lineage to the source column it is computed from or joined on.
- Measure the null rate of the candidate source columns and compare with what is normal (often zero).
- Show the link: the failing rows downstream should correspond to the source rows with nulls (for example, fact rows that reference a dimension row whose value is null, or child rows whose foreign key is null).
- Check that the source schema did not change and that the related tables are complete, so that missing reference rows are not the explanation.

Alternatives to rule out: a late or missing partition in a related table (orphans instead of nulls), duplicated rows on the other side of a reconciliation, a schema change.

Fix: request a corrected extract and reload it. Consider adding not_null tests on source columns that feed joins or money calculations.
