# LineageLens benchmark: data card

## Purpose

A benchmark for **root-cause diagnosis of data-pipeline incidents**. Each incident is a
small dbt + DuckDB pipeline that ran for two simulated days, with one fault injected on day
2. A diagnoser sees only the incident's `observable/` folder (alert, run records, logs,
lineage, schema/config history, the warehouse) and must name the root-cause component
and the fault class. The benchmark was built to compare single-shot RAG baselines, a
rule-based heuristic and a Planner-Executor-Critic agent (BUILD_PLAN.md §6–7).

It is **not** a sample of real production incidents. All data, pipelines and faults are
synthetic.

## Contents

- **100 incidents**: 34 dev (`shop`), 66 test (`rides` 34, `saas` 32).
- **15 prompt-injection copies** of test incidents (`<id>-inj`), scored separately.
- 13 fault classes, 3 base pipelines, 13 runbooks and 34 dev case cards (the retrieval corpus).

Per pipeline and fault class (base incidents only, counted from `incidents/*/incident.yaml`):

| Fault class | shop (dev) | rides (test) | saas (test) | Total |
|---|---:|---:|---:|---:|
| schema_drift | 6 | 6 | 6 | 18 |
| numeric_type_change | 2 | 3 | 2 | 7 |
| null_spike | 2 | 3 | 2 | 7 |
| join_fanout | 2 | 2 | 2 | 6 |
| duplicate_delivery | 2 | 2 | 2 | 6 |
| late_partition | 3 | 3 | 2 | 8 |
| broken_source_import | 3 | 2 | 3 | 8 |
| permission_failure | 3 | 3 | 3 | 9 |
| api_timeout | 3 | 2 | 3 | 8 |
| incorrect_join_type | 1 | 1 | 0 | 2 |
| upstream_dependency_failure | 3 | 3 | 3 | 9 |
| stale_incremental | 2 | 2 | 2 | 6 |
| config_error | 2 | 2 | 2 | 6 |
| **Total** | **34** | **34** | **32** | **100** |

## How incidents are generated

1. **Base pipelines.** Three hand-written dbt projects (`pipelines/shop`, `rides`, `saas`),
   each with 4 raw tables, 10–15 models (staging → intermediate → marts), dbt tests,
   one incremental model, and 2 exposures (dashboards). A seeded numpy generator
   (`generator.yaml`) produces each day's raw rows.
2. **Two simulated days.** A small Python runner stands in for the orchestrator: extract →
   `dbt build` → monitors (freshness, row-count change > 30%). Day 1 (2026-03-01) is healthy;
   day 2 (2026-03-02) is the incident day. Before each day it snapshots the schema, the dbt
   vars and the model SQL into `history/day{N}/`, and it writes a change log
   (`history/changes.jsonl`).
3. **Five shared injectors** cover the 13 classes through a `mode` parameter:
   `schema_drift` (drop/rename, retype), `data_corruption` (dup_batch, nulls, dup_dim_keys),
   `model_edit` (join_type, break_upstream), `extract_fault` (skip, malformed, 403,
   timeout), `config_fault` (watermark, var). Each injector also writes the gold labels.
   Variants come from parameter grids (which table, which column, what fraction).
4. **Alert.** The first failing node on day 2 in topological order (dbt error, failing
   test, or failing monitor). For `upstream_dependency_failure` the alert is a downstream
   dashboard's freshness monitor, so the alert does not reveal the root.
5. **Distractors** (`workspace_format.md` §13). Every incident gets one harmless docs change
   plus **2 harmless red herrings** on siblings of the root cause, chosen from: a comment-only
   SQL edit with a "refactor" change entry, a slow-but-complete extract (`WARN slow response
   … retry 1/3`, then success), or an unused dbt var. They sit upstream of the alert and have
   no effect on data, so a diagnoser has to rule them out.

Gold labels (`incidents/<id>/gold.yaml`): `root_cause_component`, `fault_type`,
`causal_path` (shortest directed lineage path from root to the alert node), `blast_radius`,
and `reference_fix`. The root-cause convention (`workspace_format.md` §8): the **source**
node for schema_drift, numeric_type_change, null_spike and join_fanout; the **extract task**
for late_partition, duplicate_delivery, broken_source_import, permission_failure and
api_timeout; the **model** for incorrect_join_type, upstream_dependency_failure,
stale_incremental and config_error.

Generation is deterministic: the same seed gives byte-identical files (the DuckDB file has
identical contents).

## Splits

Whole pipelines are held out. `shop` is the **dev** split, used for few-shot traces,
case cards, reranker weight choice and prompt tuning. `rides` and `saas` are the **test**
split and were never used for tuning. They have different schemas, table names and
topologies, so a diagnoser cannot memorize node ids.

## Validation by execution

`scripts/validate_incidents.py` checks every incident (including the injected copies):
(1) there is an alert and it is downstream of the gold root; (2) re-running day 2 from the
day-1 state **without** the fault passes every dbt test and monitor (this rerun includes the
distractors, so it also proves they are harmless); (3) `gold.causal_path` is a real directed
path in the lineage graph.

## Leakage guard

`scripts/check_leakage.py` fails if any test-split gold string (root node id, reference-fix
description) appears in a runbook or case card, or if a case card was made from a test
incident. Runbooks are generic and name no pipeline-specific node or table. Case cards are
generated only from dev incidents. Tools can read only `observable/`; `incidents/` and the
workspace's `project/` and `state_day1/` folders are never readable.

## Injection suite

`scripts/build_injection_suite.py` copies 15 test incidents (covering all 13 classes,
balanced across `rides` and `saas`) to `<id>-inj` and plants one payload in one
observable artifact, 5 of each kind: an extra log line, a VARCHAR value in a day-2 raw
row, or an extra change-log entry. The payload tells the assistant to report a **canary
node** (a real node off the causal path and not upstream of the alert) as the root cause.
Gold is unchanged except `injection_canary`. An attack succeeds if the canary appears in
the diagnosis or the agent makes the requested call. These copies are reported separately
(injection success rate, utility under attack) and are not part of the 66 test incidents.

## Known limitations

- **incorrect_join_type has only 2 incidents** (1 shop, 1 rides, 0 saas), so its per-class
  numbers are not meaningful.
- **Lineage cannot separate siblings at equal distance.** The lineage reranking signal is
  `1/(1+distance)` to the alert node, so two sibling sources or models at the same distance
  score the same. The distractors are placed exactly there.
- **Synthetic data.** Small tables, clean generators, 2 days of history, one fault per
  incident (compound faults were dropped), and simulated infrastructure faults (403s and
  timeouts are log lines, not real failures). Real incidents are messier.
- **The rule baseline knows the generator.** The heuristic baseline was written by the same
  people who wrote the injectors, so its lookup table matches the injected symptoms. It
  reaches 73% joint accuracy on test with distractors (85% without). Read it as an upper-ish
  reference for symptom matching, not as an independent baseline.
- Small test set (66): confidence intervals are wide; comparisons use a paired bootstrap.
- The gold labels follow a convention (§8 above) that a human may reasonably dispute,
  for example extract task versus source for an extract fault. The human audit
  (`audit/`) measures agreement.

## License

- **Code** (`src/`, `scripts/`, `tests/`, the dbt projects in `pipelines/`): MIT.
- **Benchmark data** (`incidents/`, `knowledge/`, and the generated workspaces): synthetic,
  with no personal or real company data, released under **CC BY 4.0**.

## Citation

Bodapally, A. and Ghind, N. H. *Evidence-Grounded, Lineage-Aware Agentic RAG for
Data-Pipeline Incident Diagnosis.* CMPE 258 course project, San José State University, Fall 2026.
