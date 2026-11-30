# Workspace format (contract v1)

This is the exact on-disk format shared by the simulator (writer) and the tools,
retrieval and agents (readers). The Python types are in `src/lineage_lens/schemas.py`.
A complete worked example is in `tests/fixtures/toy_incident/`. **Only the lead changes
this file.**

## 1. Folders

```
incidents/<incident_id>/            # specs + gold, NEVER readable by tools
  incident.yaml                     # IncidentSpec
  gold.yaml                         # Gold
workspaces/<incident_id>/           # generated (gitignored)
  project/                          # working copy of the dbt project (NOT observable)
  observable/                       # the ONLY folder tools may read
    alert.json                      # Alert
    manifest.json                   # dbt target/manifest.json after day 2 parse
    lineage_extras.json             # extract-task nodes + edges (§4)
    warehouse.duckdb                # final DuckDB state after day 2
    runs/day1.json, runs/day2.json  # RunRecord
    logs/extract_day{N}.log         # extractor log (§3)
    logs/dbt_day{N}.log             # dbt log in our format (§3)
    history/day{N}/schema.json      # {"<schema>.<table>": {"<column>": "<TYPE>"}}, AFTER day N's run
    history/day{N}/config.json      # {"dbt_vars": {...}, "extract": {...}} as used for day N's run
    history/day{N}/models/**.sql    # model SQL as used for day N's run (after FilePatches)
    history/changes.jsonl           # ChangeEntry per line, sorted by timestamp
```

`incident_id` = `<pipeline>-<fault_type>-<NNN>`, e.g. `shop-null_spike-002`. Injected
prompt-injection copies add `-inj`, e.g. `rides-api_timeout-004-inj`.

## 2. Time

- Day 1 logical date is **2026-03-01**, day 2 is **2026-03-02**. All timestamps are UTC
  with a `Z` suffix.
- The extract step for day N starts at `<logical_date>T05:00:00Z`, dbt starts at
  `T06:00:00Z`, and monitors run at `T06:30:00Z`.
- Log timestamps advance 1 second per line. Log messages never include measured
  durations.
- `manifest.json` is normalized: `metadata.generated_at` = `2026-03-02T06:00:00Z`,
  `metadata.invocation_id` = the day-2 run id, `invocation_started_at` and
  `run_started_at` removed, every
  `created_at` set to 0, and keys sorted.
- So the same seed gives byte-identical files (except the binary `warehouse.duckdb`,
  whose *contents* are identical).
- The alert timestamp is the time of the failing check on day 2: the FAIL/ERROR log
  line for dbt failures, `T06:30:00Z` for monitor failures.
- The **incident window** runs from the end of the day-1 run (`2026-03-01T06:30:00Z`)
  through the day-2 run. Change-log entries fall inside it. Retrieval's `incident_day`
  signal is 1 for timestamps inside the window and 0 before it.
- Change-log entries happen between the two runs (`2026-03-01T09:00:00Z` to `T18:00:00Z`).

## 3. Log line format

One event per line:

```
<YYYY-MM-DDTHH:MM:SSZ> <LEVEL> [<node_id>] <message>
```

- `LEVEL` is one of `INFO`, `WARN`, `ERROR`, written as-is with a single space after it.
- `node_id` is a lineage node id (§4). Runner-level lines use `[runner]`.
- dbt log lines, per node, in run order:
  - `INFO [<id>] START <resource_type> <name>`
  - one result line:
    - `INFO [<id>] OK <message>`
    - `ERROR [<id>] ERROR <message>`
    - `ERROR [<id>] FAIL <message>`, for a failing test
    - `INFO [<id>] PASS`
    - `WARN [<id>] SKIP <reason>`
- Extract log lines, per raw table:
  - `INFO [task.<p>.extract_<table>] START extract raw.<table> partition=<date>`
  - then either `INFO ... loaded <n> rows into raw.<table>`, or `WARN`/`ERROR` lines
    describing the fault (HTTP 403, `ReadTimeout`, parse errors, ...)
- Messages are single-line. Free text that may carry a prompt-injection payload
  appears only inside messages.

## 4. Node ids and lineage

- dbt ids are used unchanged: `source.<p>.raw.<table>`, `model.<p>.<name>`,
  `test.<p>.<...>`, `exposure.<p>.<name>`.
- Extract tasks: `task.<p>.extract_<table>`.
- `lineage_extras.json`:
  ```json
  {"nodes": [{"id": "task.toy.extract_orders", "type": "extract_task", "name": "extract_orders"}],
   "edges": [{"src": "task.toy.extract_orders", "dst": "source.toy.raw.orders", "type": "produces"}]}
  ```
- `Alert.failing_node` is **never a test node**. For a failing test it is the test's
  `attached_node` (the model or source it tests).

## 5. Run records (`runs/day{N}.json`)

`RunRecord` has one `NodeResult` per dbt node from `target/run_results.json`.
- `status` is copied from dbt: `success`/`error`/`skipped` for models, `pass`/`fail`/`warn`/`error` for tests, `no-op`/`skipped` for exposures.
- `rows_affected` comes from `adapter_response.rows_affected` when present.
- For tests, `attached_node` is filled in from the manifest.
- `monitors` holds every monitor result (§6).
- `status` is `failed` if any node errored or failed, or any monitor failed.

## 6. Monitors

- **freshness:** for each source table, `value` = hours from its newest `_loaded_at` to
  the monitor time (`<logical_date>T06:30:00Z`). It fails when `value > threshold`
  (`threshold` = 24). A normal load at 05:00Z gives 1.5; a skipped day-2 load gives 25.5.
- **row_count:** for each model whose dbt `meta.ll_monitor.date_column` is set,
  `value` = rows with `date_column = logical_date`. On day 1 it always passes. On day 2
  it fails when `|value - day1_value| / max(day1_value, 1) > threshold` (`threshold` = 0.30).
- Monitor `node_id` is the source or model checked. For upstream-dependency failures,
  the runner also checks freshness of each **exposure** (whether all of its parent models
  succeeded on that day). This is the signal used by `alert_node_override`.

## 7. Choosing the alert

Collect candidates from day 2:
- every model or source with an `error` status (signal `dbt_error`);
- every failing test's `attached_node` (`test_failure`);
- every failing monitor's node (`freshness` / `row_count`).

The alert is the candidate whose node comes first in the lineage graph's
`topological_order()`. Ties are broken in the order `dbt_error`, `test_failure`,
`freshness`, `row_count`. If the `FaultPlan` has `alert_node_override`, that node's
candidate wins.

## 8. Root-cause convention (gold labels)

| Fault classes | `root_cause_component` |
|---|---|
| schema_drift, numeric_type_change, null_spike, join_fanout | the **source** node of the affected raw table |
| late_partition, duplicate_delivery, broken_source_import, permission_failure, api_timeout | the **extract task** for that table |
| incorrect_join_type, upstream_dependency_failure, stale_incremental, config_error | the **model** whose SQL, incremental logic or variable is wrong |

`causal_path` = a directed lineage path from the root to `Alert.failing_node`. Where
several paths exist, use the shortest one, choosing the lexicographically smallest on a
tie. `blast_radius` = `LineageGraph.blast_radius(root)`.

## 9. Raw data and the FaultPlan

- Raw tables live in schema `raw` and include a `_loaded_at` TIMESTAMP column.
- Each day the extractor appends that day's batch.
- `RawMutation`s apply to the **day-2 batch**. Schema-changing ops
  (`drop_column`, `rename_column`, `retype_column`) rebuild the raw table so it has the
  new schema from day 2 on: day-1 rows are kept and cast or renamed the same way, and
  dropped columns are dropped.
- `FilePatch`es and `var_overrides` are applied to `project/` before the day-2 run, and
  are reflected in `history/day2/`.
- `ExtractFault`s change the extractor's behavior and log lines for that table on day 2.
- Each fault also writes its `change_entries`. One harmless distractor change per
  incident is always added (`kind: docs`).

## 10. Validation

`validate_incident` (1) checks there is an alert and it is downstream of the root cause,
(2) re-runs day 2 from the day-1 state **without** the FaultPlan and checks every test
and monitor passes, and (3) checks `gold.causal_path` with `LineageGraph.is_path`.

## 11. Pipelines and `generator.yaml`

Each base pipeline is a dbt project in `pipelines/<p>/` (the toy one is
`tests/fixtures/toy_pipeline/`). The dbt project `name` equals the pipeline name, so
node ids are `model.<p>.<name>`. Each pipeline has:

- `generator.yaml`: a `PipelineSpec` (schemas.py). The generator makes
  `rows_per_day` rows per raw table per day from it, using the seed, and the loader
  adds `_loaded_at = <logical_date>T05:00:00Z`. Extract tasks
  (`task.<p>.extract_<table>`) and `lineage_extras.json` are derived from its
  `raw_tables`.
- `profiles.yml` with a duckdb target whose path is `{{ env_var('LL_DUCKDB_PATH') }}`
  and schema `main`.
- Sources under source name `raw`, schema `raw`.
- The runner passes only `--vars '{"logical_date": "<date>"}'`. `var_overrides` are
  written into the project's `dbt_project.yml` `vars:`, so they show up in
  `history/day2/config.json`.
- At least one model has `meta: {ll_monitor: {date_column: <col>}}` (the row_count monitor).

Requirements for the base pipelines (`shop`, `rides`, `saas`), so every fault class can
be injected:

| Needed for | Requirement |
|---|---|
| schema_drift, numeric_type_change | staging models select named columns and cast a numeric `amount`-style column |
| null_spike | a `not_null` test on a mart's foreign-key column |
| join_fanout, incorrect_join_type | a mart that `left join`s a dimension on its key, with a `unique` test on the mart key |
| duplicate_delivery | `unique` + `not_null` tests on each staging primary key |
| stale_incremental | one `incremental` model filtering `<date_col> >= '{{ var("incremental_watermark", var("logical_date")) }}'`, with `ll_monitor` on that date column |
| config_error | one model filtering on a list var (e.g. `valid_statuses`) declared in `dbt_project.yml` |
| upstream_dependency_failure | an intermediate model with at least 2 downstream marts, and 2 exposures |
| all | 4 raw tables, 10–15 models (staging → intermediate → marts), deterministic SQL |

## 12. Knowledge files (global retrieval corpus)

Runbooks: `knowledge/runbooks/<fault_type>.md`, one per fault class. They are generic and
**must not mention any pipeline-specific node id or table name**:

```markdown
---
id: rb-<fault_type>
title: <short title>
fault_types: [<fault_type>]
---
<body: symptoms, how to confirm with the tools, usual root component, alternatives to
rule out, next action. About 150-250 words.>
```

Case cards: `knowledge/case_cards/<incident_id>.md`, generated from **dev-split incidents
only** (Wave 2, `sim/cards.py`):

```markdown
---
id: cc-<incident_id>
incident_id: <incident_id>
pipeline: <pipeline>
fault_type: <fault_type>
root_cause_component: <node id>
---
<body: 2-4 sentences: what was observed, what the cause was, how it was fixed.>
```

Retrieval turns each file into one `Chunk` (`source` = `runbook` / `case_card`,
`chunk_id` = the front-matter `id`). A case card's `nodes` = `[root_cause_component]`;
a runbook's `nodes` = `[]`.

## 13. Distractors (v1.4)

Besides the docs change, the runner adds **2 harmless red herrings** to every incident,
chosen with `default_rng([seed, 4])` from three kinds:

| Kind | What is observable | Effect on data |
|---|---|---|
| `sql` | a comment line prepended to a model's SQL + a `model_sql` change entry ("refactor: tidy column aliases") | none |
| `slow` | `WARN slow response … retry 1/3` then `INFO retry succeeded … loaded N rows` in the extract log | none (full load) |
| `var` | an unused dbt var added to `dbt_project.yml` + a `dbt_var` change entry | none |

Targets are **siblings of the root cause**: models or raw tables that feed the same
downstream nodes as the root but are not on its path. They sit upstream of the likely
alert, so an agent has to rule them out. They are recorded in `plan.json` `distractors`
(never observable) and saved to `state_day1/distractors.json`. `rerun_day2` always
applies them, so a clean validation rerun also proves they are harmless.
