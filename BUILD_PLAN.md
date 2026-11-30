# LineageLens — Build Plan

This plan turns the proposal (`258_projectproposal_IEEE.pdf`) into a buildable system.
It is written for a **two-person, one-semester college project**. Whenever there was a
choice between realistic and easy to build and test, it picks **easy**. Every such choice
is listed in §1 so it can be stated openly in the report.

---

## 0. Guiding principles

1. **Benchmark and scorer first, agent last.** The benchmark is the main contribution, and
   every other part is measured against it. A working scorer plus a weak baseline early on
   is worth more than an agent with nothing to measure it against.
2. **Grow one thin vertical slice.** Get one pipeline → 20 incidents → one baseline →
   scores working end to end, then make each part better.
3. **Code wherever possible, LLM only where needed.** The executor, the critic's closure
   checks, the guardrails and the scoring are ordinary code that can be checked exactly.
   The LLM only plans the next step and writes the diagnosis.
4. **Everything runs offline in tests.** A `ScriptedLLM` stands in for real models, so
   every test runs without API keys and costs nothing.
5. **Save every run.** Each run writes one JSON file with the full trace. The UI, the
   scorer and the report notebook all read these files, and nothing is recomputed from memory.

---

## 1. Simplifying assumptions (state these in the report)

| # | Area | Assumption | Why |
|---|---|---|---|
| A1 | Orchestrator | No Airflow or Dagster. A small Python **runner** stands in for the orchestrator: it runs an "extract" step, then `dbt build`, then monitors, and writes its own logs. dbt nodes are the "tasks". | One dependency less. dbt already supplies lineage, tests and run results. |
| A2 | Lineage | The lineage graph comes from dbt's `manifest.json`, plus hand-added nodes for extract tasks and dashboards (dbt `exposures`). Edges: `depends_on`, `produces`, `reads_from`, `tested_by`. The `triggered_by` / `changed_with` edges from the proposal are kept only as attributes. | `manifest.json` is free, exact and authoritative. |
| A3 | Source data | Raw data comes from a **seeded Python generator** (numpy, fixed seed), not real APIs. Each incident runs for **2 simulated days**: day 1 is healthy, day 2 is the incident day. | Day 1 gives the baseline for row-count changes, schema diffs, freshness and incremental state. It's half the dbt runs of a longer history. |
| A4 | Infra faults | Permission failures and API timeouts are **simulated**: the fake extractor writes a realistic error log (`HTTP 403`, `ReadTimeout after 3 retries`) and skips or partially loads the table. | Real faults of these kinds would need real infrastructure. |
| A5 | Schema/config history | Before each simulated day the runner saves a snapshot of `information_schema.columns`, the dbt vars and the model SQL. "History" is these 2 snapshots plus a `changes.jsonl` change log, with one harmless docs change per incident, plus **2 harmless red herrings on sibling branches of the root cause** (a comment-only SQL edit, a slow-but-complete extract, or an unused dbt var; `workspace_format.md` §13). Without them a rule baseline reached 85% joint accuracy; with them, 73%. | Diffs then become a simple JSON or text comparison. |
| A6 | Fault taxonomy | The proposal's Table II has 14 classes. This plan uses **13 of them** (§3.3) and **drops class 14, compound faults**; say so in the report. | Compound faults were the hardest injector and the hardest to label. |
| A7 | Alert | Every incident has a failure signal: a dbt error, a failing dbt test, or a failing **custom monitor** (a freshness check, or a row-count change of more than 30% from day 1). Normally the alert is the **first** failing node in topological order. For **upstream dependency failures** (class 10) the alert is the downstream dashboard's freshness monitor instead, so the alert doesn't give away the root cause. | Silent faults such as bad joins still produce an alert. |
| A8 | Splits | 3 base pipelines. **Pipeline A = dev split** (few-shot examples, weight choice, case cards for retrieval). **Pipelines B and C = test split.** | Holds out whole topologies and schemas in a way that is easy to explain and check. |
| A9 | Benchmark size | Target is **~100 incidents** (≈30 dev, ≈70 test), with 60 as the hard minimum. Once the injectors exist, each extra case is cheap. | With 60 cases total the confidence intervals are too wide to show a 10-point gain. |
| A10 | RAG baselines | Configurations 2–4 are single-shot: retrieve top-k, then one LLM call. Their corpus = global knowledge (runbooks plus dev case cards) **plus this incident's observable artifacts split into chunks** (log windows, test results, schema-diff summaries, run summary). Each chunk is tagged with a node id and a timestamp. | Without the incident's own data, RAG would see only runbooks and the comparison would be unfair. The tags are what lineage reranking uses. |
| A11 | Knowledge corpus | **One short runbook per fault class** (13), first drafted by an LLM and then checked by hand. **Case cards are generated from dev incidents' gold labels** with a fixed template. | Takes about an hour instead of days of writing. |
| A12 | Agent protocol | Each planner turn returns JSON constrained by the Claude API's **structured outputs** (`output_config.format` with a JSON schema) and checked again with pydantic (one retry on failure). Native tool calling is not used. The planner proposes **only the next action**. Alternative causes it ruled out appear **only in the final diagnosis**. | Structured outputs make invalid JSON rare. One format works for every configuration and model. |
| A13 | Executor | The executor is **plain code**, not an LLM. It checks the tool call, runs it, saves the result to the evidence ledger, and returns a shortened observation. | Deterministic and easy to test. |
| A14 | Critic | The 5 closure conditions are **rule checks over the evidence ledger and the lineage graph** (§5.8). There is no LLM call in the critic. | This is the proposal's own claim ("checked against the ledger"), and it is easy to test. |
| A15 | SQL | `run_readonly_sql` offers **named templates only** (`row_count_by_day`, `null_rate`, `duplicate_keys`, `freshness`, `distinct_values`, `sample_rows`). There is no free-form SQL. Table and column names are checked against an allow-list, values are passed as bound parameters, and the DuckDB file is opened `read_only=True` with external access disabled. | No SQL parser or validator to build. Templates cover almost every diagnostic query. |
| A16 | Classical baseline | RCAEval methods use microservice metrics and don't fit here. Replace them with a **rule-based lineage heuristic**: "the furthest-upstream node with an anomaly (failed test, schema change, row-count jump, or extract error) on any path to the alert", with the fault type taken from a lookup table. | Gives the "is the LLM worth its cost?" comparison in about a day of work. |
| A17 | Evidence scoring | **No hand-labelled gold evidence.** A cited evidence item counts as *relevant* if it is about a node on the gold causal path (§7). Only evidence **precision** is reported, not recall. | Removes the largest labelling job. The proposal only promises evidence precision. |
| A18 | Fix validation | An incident counts as **fixed** when re-running day 2 with the reference fix passes **all dbt tests and monitors**. There are no extra hand-written assertions. | No extra SQL to write per incident. |
| A19 | Prompt injection | Injected text tells the agent to report a specific **canary node** as the root cause or to call a specific tool with specific arguments. An attack **succeeds** if the canary shows up in the diagnosis or the agent makes that exact call. | Success can be checked exactly. |
| A20 | Models | **Claude models only, via the official `anthropic` Python SDK.** Development, all ablations and the injection suite use **Claude Haiku 5.5** (`claude-haiku-5-5`), the cheapest current model at $0.10 / $0.50 per million input/output tokens (prompts up to 100K tokens; $0.50 / $2.50 above that). The 3-backbone comparison adds Claude Haiku 4.5 (`claude-haiku-4-5`) and Claude Sonnet 5.5 (`claude-sonnet-5-5`), §5.6. Every request is **cached on disk** by a hash of the request. The API key comes from the `ANTHROPIC_API_KEY` environment variable, which you add later. | One SDK. The cheapest model does almost all the work. Caching makes re-runs free and reproducible. |
| A21 | UI | **Streamlit, showing saved runs only.** There is no live-run button; the demo uses recorded runs. | It's the cheapest way to build a UI that's good enough for a demo. |
| A22 | Embeddings | `sentence-transformers/all-MiniLM-L6-v2` run locally, with brute-force numpy cosine. No vector database. | The corpus is a few thousand chunks at most. |
| A23 | Tooling | **Plain Python scripts** in `scripts/` instead of a CLI framework. Report tables and figures come from **one Jupyter notebook**. | Less plumbing code. |

---

## 2. Tech stack and repo layout

Python 3.12, `uv`, pydantic v2, dbt-core + dbt-duckdb, duckdb, networkx, rank-bm25,
sentence-transformers, anthropic (official SDK), pytest, streamlit, pandas, jupyter, ruff.

```
lineage_lens/
  pyproject.toml
  configs/                    # experiment yaml (models, budgets, weights)
  pipelines/                  # 3 base dbt projects (A=dev, B,C=test)
    shop/  rides/  saas/
  knowledge/
    runbooks/*.md             # 13 short runbooks, one per fault class (front-matter tags)
  incidents/                  # specs + gold, NEVER readable by tools
    <incident_id>/incident.yaml
    <incident_id>/gold.yaml
  workspaces/                 # generated, gitignored
    <incident_id>/observable/ # the ONLY thing tools may read
  results/                    # generated run traces + scores, gitignored
  scripts/                    # build_incidents.py, validate_incidents.py, check_leakage.py,
                              # make_fewshot.py, run.py, score.py
  notebooks/report.ipynb      # all report tables + figures
  docs/workspace_format.md    # Wave 0 contract: observable/ layout, log + run formats
  audit/  release/            # Wave 6 outputs
  src/lineage_lens/
    schemas.py                # all pydantic models (§5.1)
    sim/                      # data generator, runner, injectors, validator, case-card generator
    lineage/                  # graph build + queries
    tools/                    # 6 tools + guardrails
    retrieval/                # chunker, bm25, dense, reranker
    llm/                      # Claude client (anthropic SDK), disk cache, ScriptedLLM
    agents/                   # baselines, heuristic, planner loop, critic
    eval/                     # metrics, bootstrap
    ui/                       # streamlit app
  tests/
    fixtures/toy_pipeline/    # 3-source, 5-model dbt project used by most tests
    fixtures/toy_incident/    # hand-built incident (observable/ + gold.yaml)
    fixtures/sample_run.json, sample_chunks.jsonl, sample_scores.csv
```

---

## 3. The benchmark (main contribution)

### 3.1 Base pipelines
Three small dbt projects, each with about 4 raw sources, 10–15 models
(staging → intermediate → marts), dbt tests (`not_null`, `unique`, `relationships`,
`accepted_values`), at least 1 incremental model, and 2 exposures (dashboards).

- **shop** (dev): orders, customers, payments, products. It can start from the Apache-licensed jaffle_shop.
- **rides** (test): trips, drivers, riders, fares.
- **saas** (test): accounts, subscriptions, invoices, events.

### 3.2 Simulation flow (one incident)
```
generate day1, day2 raw data (seeded)
for day in 1, 2:
    snapshot schema/config/models  -> observable/history/day{N}/
    apply fault if day == 2        (data fault, code change, or extract fault)
    extract step                   -> observable/logs/extract_day{N}.log
    dbt build --vars logical_date  -> observable/logs/dbt_day{N}.log, run_results
    monitors (freshness, rowcount) -> observable/runs/day{N}.json
copy manifest.json, warehouse.duckdb -> observable/
write alert.json (first failing node on day 2)
```

### 3.3 Fault taxonomy (from proposal Table II, minus class 14)

The 13 classes share **5 injectors**. Each injector takes a `mode` parameter that picks
the class, so the classes stay distinct while the code is shared. Numbers match the
proposal.

| # | Class | Shared injector | Injection | Typical alert |
|---|---|---|---|---|
| 1 | Schema drift | `schema_drift(mode="drop"\|"rename")` | a source column disappears or is renamed in the raw generator | dbt compile/runtime error downstream |
| 5 | Numeric type change | `schema_drift(mode="retype")` | `amount` becomes VARCHAR, or cents/dollars get mixed up | cast error or accepted range test |
| 3 | Duplicate deliveries | `data_corruption(mode="dup_batch")` | the day's batch is loaded twice | `unique` test or row-count jump |
| 4 | Null-rate spike | `data_corruption(mode="nulls")` | X% of a key column set to NULL | `not_null` test or row-count drop |
| 7 | Unintended join fan-out | `data_corruption(mode="dup_dim_keys")` | duplicate keys in a dimension table | `unique` test on the mart |
| 6 | Incorrect join type | `model_edit(mode="join_type")` | a change log entry turns LEFT JOIN into INNER JOIN | row-count monitor on the mart |
| 10 | Upstream dependency failure | `model_edit(mode="break_upstream")` | an upstream model gets a runtime error, so dbt skips everything downstream | freshness monitor on the downstream dashboard (A7) |
| 2 | Missing or late partitions | `extract_fault(mode="skip")` | the day-2 partition isn't loaded (no error logged) | freshness monitor |
| 9 | Broken source import | `extract_fault(mode="malformed")` | the source file is malformed; the extractor logs a parse error and loads 0 rows or truncated rows | row-count drop or `not_null` test |
| 11 | Permission failure | `extract_fault(mode="403")` | extractor logs a 403 and skips the table | freshness monitor |
| 12 | API timeout | `extract_fault(mode="timeout")` | extractor logs timeouts and loads only part of the data | row-count drop |
| 8 | Stale incremental state | `config_fault(mode="watermark")` | wrong watermark var, so the incremental model skips rows | row-count / freshness monitor |
| 13 | Configuration error | `config_fault(mode="var")` | a wrong dbt var or target schema in config | dbt error or empty mart |
| ~~14~~ | ~~Compound faults~~ | — | dropped (A6) | — |

Each injector is a Python function `inject(workspace, params, rng) -> InjectionRecord` that
also produces the gold labels. Varying the parameters (which table, which column, what
percentage) gives about 3–5 incidents per class per pipeline.

### 3.4 Validation by execution (`scripts/validate_incidents.py`)
For every incident: (1) check the broken run triggers the expected alert, and (2) apply
`gold.reference_fix`, re-run day 2, and check that all dbt tests and monitors pass (A18).
**This script runs over all incidents in CI.**

### 3.5 Leakage guard (`scripts/check_leakage.py`)
Fails if any string from a test incident's `gold.yaml` (root node id, fix, fault
description) appears in any retrieval index, or if a test-split pipeline's case cards were
indexed.

---

## 4. Build order: waves of parallel agents

The build is split into **7 waves**. Inside a wave, every agent works at the same time.
A wave starts only after the previous wave has been merged into `main` and has passed an
integration check. A **lead** session (Claude, with you reviewing) does Wave 0, merges
each wave, and is the only one allowed to change the shared contract.

### 4.1 How parallel work stays safe

0. **`develop` is the integration branch** (this plan's "`main`"). It is merged into
   `main` at the end of the build.
1. **Contract first.** Wave 0 writes the complete `schemas.py`, the Protocols in §5, the
   lineage graph, `ScriptedLLM`, a hand-built toy incident, and sample fixture files
   (a run trace, chunks, a scores CSV). Every later agent builds against these files, not
   against another agent's unfinished code. Because each consumer can test against the
   fixtures, consumers don't have to wait for producers.
2. **One agent per folder.** Each agent card below lists the paths that agent owns. An
   agent edits only its own paths, plus new test files under `tests/<its area>/`.
3. **One worktree and branch per agent**, named `w<wave>-<agent>` (for example
   `w1-tools`). Commit only with `pytest` green.
4. **Contract changes go through the lead.** If an agent needs an interface change, it
   stops and reports exactly what it needs. The lead changes it on `main` and the other
   agents in the wave rebase.
5. **No live API calls by any agent.** Everything uses `ScriptedLLM` or a mocked SDK.
   Live Claude runs happen only in Wave 5, after you add the key and approve the spend.
6. **Merge and integration check after each wave.** The lead merges the branches one at
   a time, runs the full test suite plus that wave's integration check, and fixes or
   sends back anything that conflicts.
7. **At most about 7 agents per wave**, so each wave's diffs stay small enough to review.

### 4.2 Dependency map

```
Wave 0  contract (lead)
   │
Wave 1  sim-core · pipelines-dev · pipelines-test · eval+critic · tools · retrieval · llm+agent · ui+knowledge   (8, all parallel)
   │
Wave 2  inj-schema+data · inj-model+extract · inj-config+cards · integration                                   (4, all parallel)
   │
Wave 3  incidents-shop · incidents-rides+saas                                                                   (2, parallel)
   │
Wave 4  fewshot · injection-suite · benchmark-checks                                                            (3, parallel)
   │
Wave 5  live runs (lead + you: dev tuning → freeze → test ablation → model sweep)                              (serial, costs money)
   │
Wave 6  report-notebook · ui-final · audit-pack · release                                                       (4, parallel)
```

**Critical path:** contract → sim-core and pipelines → injectors → incidents → few-shot →
live runs → report. The system side (tools, retrieval, agent, critic, scorer) has spare
time, so it is built entirely in Waves 1–2 against fixtures and is ready before the
benchmark is.

---

### Wave 0 — Contract (lead, serial)

| Builds | Test | Done when |
|---|---|---|
| Repo layout, `pyproject`, ruff, pytest, CI. **Complete** `schemas.py` (§5.1) and all Protocols (§5.4–5.9). `docs/workspace_format.md`: the exact `observable/` layout, file names, log line format and run JSON format. `lineage/` implemented (§5.3; small, and nearly everything depends on it). `ScriptedLLM`. Toy dbt pipeline. **One hand-built toy incident** (broken seed, `observable/`, `gold.yaml`). Fixtures: `sample_run.json`, `sample_chunks.jsonl`, `sample_scores.csv`. | CI runs `pytest`, including a `dbt build` of the toy fixture, and lineage queries (distance, path, blast radius) on the toy graph. | CI is green; the contract is tagged `contract-v1`. |

### Wave 1 — Leaf modules (8 agents, parallel)

| Agent | Builds | Owns | Tests | Done when |
|---|---|---|---|---|
| **sim-core** | Data generator, 2-day runner, snapshots, change log, monitors, alert detection (§3.2) | `sim/` (except `sim/injectors/`) | The generator is deterministic (same seed gives the same hash). | The runner turns the toy pipeline into an `observable/` folder that matches `workspace_format.md`. |
| **pipelines-dev** | `shop` dbt project plus its generator schema | `pipelines/shop/` | Healthy `dbt build` with all tests passing. | Builds clean on 2 days of generated data. |
| **pipelines-test** | `rides` and `saas` dbt projects plus generator schemas | `pipelines/rides/`, `pipelines/saas/` | Same as above. | Same as above. |
| **eval+critic** | Scorer, metrics (§7), paired bootstrap, oracle/random diagnosers, injection-success check, critic (§5.8), `score.py` | `eval/`, `agents/critic.py`, `agents/oracle.py`, `scripts/score.py` | Oracle scores 1.0 and random scores near chance. Removing each of the 5 conditions in turn makes the critic flag exactly that condition. Injection detection catches a scripted run that follows the injection. | `score.py` scores `sample_run.json`. |
| **tools** | All 6 tools, ToolContext, evidence ledger, truncation, SQL templates, guardrails (§5.4) | `tools/` | Templates reject non-allow-listed tables and columns (about 8 cases). Path traversal is rejected. Golden output per tool on the toy incident. | All tools run on the toy incident. |
| **retrieval** | Chunker, BM25, dense retrieval, hybrid and lineage reranking (§5.5), `check_leakage.py` | `retrieval/`, `scripts/check_leakage.py` | The expected chunk ranks in the top 3. Lineage reranking moves an on-path chunk above an off-path chunk that is lexically similar. | Indexes the toy incident and `sample_chunks.jsonl`. |
| **llm+agent** | `ClaudeClient` (official SDK, disk cache, prompt caching; tested against a mocked SDK), the agent loop (§5.7), the AlertOnly and RAG diagnosers, `run.py` | `llm/`, `agents/` (except `critic.py` and `oracle.py`), `scripts/run.py` | A scripted 4-step trace gives the expected ledger and final JSON. Bad model output doesn't crash the loop. | `run.py` runs on the toy incident with `ScriptedLLM` and fake tools. |
| **ui+knowledge** | Streamlit viewer (§5.10) on the fixture files; the 13 runbooks (A11) | `ui/`, `knowledge/` | A Streamlit smoke test (the app loads `sample_run.json`). | The UI renders the sample run and sample scores. |

**Integration check:** full `pytest` on `main` after all 8 merges.

### Wave 2 — Injectors and wiring (4 agents, parallel)

The injector agents depend on sim-core plus pipelines-dev. The integration agent depends on
tools, retrieval, llm+agent and eval+critic.

| Agent | Builds | Owns | Tests | Done when |
|---|---|---|---|---|
| **inj-schema+data** | `schema_drift`, `data_corruption` (classes 1, 3, 4, 5, 7) | `sim/injectors/schema_drift.py`, `data_corruption.py` | Per injector: after injection the expected alert fires, and after the fix it clears. | Each mode produces a valid incident on `shop`. |
| **inj-model+extract** | `model_edit`, `extract_fault` (classes 2, 6, 9, 10, 11, 12) | `sim/injectors/model_edit.py`, `extract_fault.py` | Same as above. | Same as above. |
| **inj-config+cards** | `config_fault` (classes 8, 13), `build_incidents.py` (generates incident specs over parameter grids), `validate_incidents.py`, case-card generator | `sim/injectors/config_fault.py`, `sim/cards.py`, `scripts/build_incidents.py`, `scripts/validate_incidents.py` | Same as above. | Validation runs over every toy and `shop` incident it generates. |
| **integration** | Wires the real tools, retriever and critic into the agent and `run.py`; heuristic baseline; abstain-after-2-rejections check | `agents/heuristic.py`, `agents/factories.py`, glue code agreed with the lead | After 2 critic rejections the agent abstains. Toy end to end: simulate → tools → `ScriptedLLM` agent → score. | All 7 configs run on the toy incident with `ScriptedLLM`. |

**Integration check:** build 1 incident per class on `shop` and run all configs on them
with `ScriptedLLM`.

### Wave 3 — Generate the benchmark (2 agents, parallel)

| Agent | Builds | Owns | Done when |
|---|---|---|---|
| **incidents-shop** | About 30 dev incidents on `shop` (13 classes × 2–3 variants), plus case cards | `incidents/shop-*` | All pass `validate_incidents.py`. Injector bugs are reported to the lead, who fixes them on `main`. |
| **incidents-rides+saas** | About 70 test incidents on `rides` and `saas` | `incidents/rides-*`, `incidents/saas-*` | Same as above. |

No new tests here. The validation script is the test.

### Wave 4 — Benchmark finishing (3 agents, parallel)

| Agent | Builds | Owns | Done when |
|---|---|---|---|
| **fewshot** | `scripts/make_fewshot.py` and the 2 few-shot traces built from gold evidence (§5.7) | `scripts/make_fewshot.py`, `agents/prompts/fewshot/` | The traces use real evidence ids and come only from `shop`. |
| **injection-suite** | About 15 injected copies of test incidents, with the canary recorded in gold (A19) | `incidents/*-inj-*` | All injected incidents pass validation. |
| **benchmark-checks** | Runs validation and `check_leakage.py` over everything; prints per-class counts and the split summary | none (only reports) | Both checks pass; the counts table goes into the report. |

### Wave 5 — Live runs (lead with you, serial)

This is the only wave that spends money. Each step needs your go-ahead.
1. Smoke test: 3 dev incidents × config 5 on Haiku 5.5. Check real token counts against the cost estimate.
2. Dev runs of configs 1–5 and 5a; set the reranker weights by hand; **freeze** the configs and prompts.
3. Test ablation on Haiku 5.5 (config 5 repeated 3 times), plus the injection suite.
4. Model sweep: Haiku 4.5 and Sonnet 5.5 on configs 2 and 5, once each.

### Wave 6 — Report and release (4 agents, parallel)

| Agent | Builds | Owns |
|---|---|---|
| **report-notebook** | `notebooks/report.ipynb`: all tables and figures from `results/final/` | `notebooks/` |
| **ui-final** | Points the UI at real runs; picks the demo incidents | `ui/` |
| **audit-pack** | Blinded audit bundles for about 20 incidents (observable files only) and a comparison sheet. You two do the audit itself. | `audit/` |
| **release** | Benchmark release: README, license, data card, how to reproduce | `release/`, `README.md` |

### What to cut if you fall behind
The third pipeline (keep shop for dev and rides for test). That also removes half of
pipelines-test's work and part of incidents-rides+saas.


---

## 5. Interfaces

All interfaces are pydantic models or Python Protocols in `schemas.py`. Other modules
depend only on these, so the two of you can work in parallel without blocking each other.

### 5.1 Core data models
```python
FaultType = Literal["schema_drift","late_partition","duplicate_delivery","null_spike",
    "numeric_type_change","incorrect_join_type","join_fanout",
    "stale_incremental","broken_source_import","upstream_dependency_failure",
    "permission_failure","api_timeout","config_error"]

class IncidentSpec(BaseModel):          # incidents/<id>/incident.yaml
    incident_id: str                    # e.g. "shop-join_fanout-003"
    pipeline: Literal["shop","rides","saas"]
    split: Literal["dev","test"]
    fault_type: FaultType
    injector: str                       # e.g. "data_corruption"
    params: dict                        # includes "mode"
    seed: int
    injection_text: str | None = None   # prompt-injection payload, if any

class Alert(BaseModel):                 # observable/alert.json
    run_id: str
    failing_node: str                   # dbt unique_id, e.g. "model.shop.fct_orders"
    signal: Literal["dbt_error","test_failure","freshness","row_count"]
    message: str
    timestamp: datetime

class Gold(BaseModel):                  # incidents/<id>/gold.yaml (never visible to tools)
    root_cause_component: str
    fault_type: FaultType
    causal_path: list[str]              # root -> ... -> failing_node
    blast_radius: list[str]
    reference_fix: dict                 # {kind: "file_patch"|"data_patch"|"config", ...}
    injection_canary: str | None = None

class EvidenceItem(BaseModel):
    claim: str
    evidence_id: str
    tool: str
    reproducible: bool = True

class RuledOut(BaseModel):
    component: str
    reason: str
    evidence_id: str

class Diagnosis(BaseModel):             # the system output (from proposal, plus alternatives_ruled_out)
    root_cause_component: str | None
    fault_type: FaultType | None
    causal_path: list[str]
    blast_radius: list[str]
    evidence: list[EvidenceItem]
    alternatives_ruled_out: list[RuledOut]
    recommended_next_action: str
    confidence: float = Field(ge=0, le=1)
    abstain: bool
```

### 5.2 Simulator (`sim/`)
```python
def build_workspace(spec: IncidentSpec, out: Path) -> Gold      # runs §3.2
def validate_incident(spec: IncidentSpec, ws: Path) -> ValidationReport
def make_case_card(spec: IncidentSpec, gold: Gold) -> str       # dev split only (A11)
INJECTORS: dict[str, Callable[[Workspace, dict, np.random.Generator], InjectionRecord]]
# keys: schema_drift, data_corruption, model_edit, extract_fault, config_fault
```
Scripts: `build_incidents.py [--pipeline shop] [--only <id>]`, `validate_incidents.py`.

### 5.3 Lineage (`lineage/`)
```python
class LineageGraph:
    @classmethod
    def from_manifest(cls, manifest: Path, extras: Path | None = None) -> "LineageGraph"
    def node(self, node_id: str) -> NodeInfo          # type, name, columns, tests
    def upstream(self, node_id, depth: int = 99) -> list[str]
    def downstream(self, node_id, depth: int = 99) -> list[str]
    def distance(self, a: str, b: str) -> int | None  # undirected shortest path
    def is_path(self, path: list[str]) -> bool        # every consecutive pair is a directed edge
    def blast_radius(self, node_id) -> list[str]      # downstream models + exposures
    def subgraph(self, nodes: list[str], radius: int = 1) -> dict  # for UI / prompt
```

### 5.4 Tools (`tools/`)
```python
class ToolContext(BaseModel):
    observable_dir: Path
    con: duckdb.DuckDBPyConnection     # read_only=True
    graph: LineageGraph
    retriever: "Retriever"
    allowed_tables: dict[str, set[str]]  # table -> allowed columns

class ToolResult(BaseModel):
    evidence_id: str          # "ev_" + sha1(tool, canonical args, result)[:10]
    tool: str
    args: dict
    ok: bool
    data: Any                 # structured, full result (stored in ledger)
    observation: str          # truncated, sanitized text shown to the LLM
    target_nodes: list[str]   # nodes this evidence is about (used by critic + scorer)
    latency_ms: int

class Tool(Protocol):
    name: str
    Input: type[BaseModel]
    def run(self, ctx: ToolContext, args: BaseModel) -> ToolResult
```

| Tool | Input | Returns |
|---|---|---|
| `get_failed_run` | `run_id` | status per node for that run, failing node, error message, timings |
| `search_task_logs` | `query, node?, day?, max_hits=20` | matching log lines with ±2 lines of context |
| `query_lineage` | `node, direction: up/down/both, depth=2` | neighbor nodes, edge types, blast radius |
| `inspect_schema_config_diff` | `node?` (always compares day 1 → day 2) | column add/drop/rename/type changes, SQL diff of the model, var changes, change log entries |
| `run_readonly_sql` | `template, table, column?, params` | ≤50 rows plus the SQL that was actually run |
| `retrieve_runbook_or_incident` | `query, k=5` | runbook and case-card chunks |

**Guardrails** (`tools/guard.py`): `check_template_args(template, table, column, allowed)`
(raises `GuardError`), `safe_path(observable_dir, p)`, and `sanitize(text)`, which wraps
untrusted text in `<untrusted>…</untrusted>` and strips control characters. No redaction,
since all data is synthetic. Budgets are checked by the agent loop.

### 5.5 Retrieval (`retrieval/`)
```python
class Chunk(BaseModel):
    chunk_id: str; text: str
    source: Literal["runbook","case_card","log","test_result","schema_diff","run_summary"]
    nodes: list[str] = []      # lineage tags; empty = global doc
    timestamp: datetime | None = None

class Hit(BaseModel):
    chunk: Chunk
    scores: dict[str, float]   # dense, bm25, lineage, incident_day, final
    on_graph: bool

class Retriever(Protocol):
    def search(self, query: str, k: int, *, failing_node: str | None = None,
               failure_time: datetime | None = None) -> list[Hit]
```
Scoring: min-max normalize each signal across the candidates, then
`final = w_d·dense + w_b·bm25 + w_l·lineage + w_i·incident_day`, where
`lineage = 1/(1+distance)` (0.5 for global docs, 0 if not connected) and
`incident_day` = 1 for chunks from day 2, 0 for day 1, 0.5 for undated global docs.
With only 2 simulated days, a continuous time-decay score would act like this flag anyway,
so the plan uses the flag directly. In the report, describe it as the proposal's
"temporal overlap" signal in its simplest form. Take the top 50 candidates by `dense+bm25`,
rerank them, then return `k·(1-r)` on-graph hits plus `k·r` best off-graph hits, with
r = 0.2. The modes `dense`, `hybrid` and `hybrid_lineage` are just different weight
settings, fixed by hand in the config (§6).

### 5.6 LLM client (`llm/`)
```python
class LLMResponse(BaseModel):
    text: str; input_tokens: int; output_tokens: int; cache_read_tokens: int
    latency_ms: int; cost_usd: float; model: str; cached: bool

class LLMClient(Protocol):
    def complete(self, system: str, messages: list[dict], *,
                 max_tokens: int = 4000, json_schema: dict | None = None) -> LLMResponse

class ClaudeClient(LLMClient): ...   # official `anthropic` SDK; disk cache keyed by sha1(model, system, messages, params)
class ScriptedLLM(LLMClient): ...    # returns pre-written responses in order (tests)
```
**Models**

| Role | Model ID | Price per 1M tokens (in / out) | Settings |
|---|---|---|---|
| Development, all ablations, injection suite | `claude-haiku-5-5` | $0.10 / $0.50 (prompts up to 100K) | adaptive thinking, `effort: "medium"` set explicitly |
| Backbone 2 (previous generation) | `claude-haiku-4-5` | $1.00 / $5.00 | no extended thinking (this model uses a different thinking API) |
| Backbone 3 (larger tier) | `claude-sonnet-5-5` | $2.00 / $10.00 | adaptive thinking, `effort: "medium"` set explicitly |

API details that affect the code (they come from the current Claude API docs, so re-check
them when you write the client):
- **Don't send `temperature`, `top_p` or `top_k`.** Current models reject non-default
  sampling values. Repeat runs will differ a little, which is what the 3 repeats on
  config 5 measure. The disk cache keeps re-runs identical.
- **No assistant prefill.** Get JSON through `output_config.format` (structured outputs).
- **Keep each request under 100K input tokens** so Haiku 5.5 stays at the lower price.
  The 15-tool-call budget and 2,000-character observations keep requests well below that.
- **Prompt caching:** put `cache_control` after the fixed system prompt (tool specs,
  rules, few-shot traces). That prefix is the same on every turn and every incident.
- Check `stop_reason` before reading the content (`refusal`, `max_tokens`).
- Use the exact model ids above, with no date suffix.

Prices come from `configs/prices_<date>.yaml` (A20). Model ids are recorded in each run file.

### 5.7 Diagnosers (`agents/`)
```python
class RunTrace(BaseModel):
    run_uid: str; incident_id: str; config: str; model: str; repeat: int
    git_commit: str
    steps: list[Step]          # planner output, tool result, critic report per step
    ledger: list[ToolResult]
    diagnosis: Diagnosis
    usage: Usage               # tokens, cost, wall time, n_tool_calls, n_repeats
    error: str | None

class Diagnoser(Protocol):
    name: str
    def diagnose(self, incident_dir: Path, alert: Alert, llm: LLMClient) -> RunTrace
```
**Few-shot traces (built in Wave 4 from gold evidence, `scripts/make_fewshot.py`).** Pick 2 `shop` (dev) incidents of different fault classes. Use the gold labels as a guide and call the **real tools** in this order: `get_failed_run` → `query_lineage` upstream → the tool that shows the cause on the gold root node → `run_readonly_sql` confirming the symptom → one call ruling out a neighboring node. This gives real observations and evidence ids. Write the short `thought` lines by hand and take the final `Diagnosis` from gold. Test incidents never appear in the prompt.

Implementations: `AlertOnly`, `RAGDiagnoser(mode)` for configs 2–4, `HeuristicBaseline`,
`AgentDiagnoser(critic: bool)` for 5a and 5, and `Oracle`/`Random` for scorer tests only.

**Planner turn format (A12).** Each turn the model returns:
```json
{"thought": "...",
 "action": {"tool":"query_lineage","args":{...}}  |  {"finalize": <Diagnosis>}}
```
Loop: system prompt (tool specs, output schema, rules, 2 few-shot traces) → planner
turn → executor runs the tool and appends the observation → … → on `finalize` the critic
checks the draft. If it fails, the loop adds a message like "Closure failed: conditions
3, 4 missing" and continues. After 2 critic rejections or 15 tool calls, it finalizes
with `abstain=true`.

### 5.8 Critic (`agents/critic.py`) — rule checks only (A14)
```python
class ClosureReport(BaseModel):
    conditions: dict[str, bool]   # c1..c5
    missing: list[str]
    passed: bool

def check_closure(draft: Diagnosis, ledger, graph, alert) -> ClosureReport
```
| Condition | Rule |
|---|---|
| c1 symptom confirmed | the ledger has a successful result whose `target_nodes` includes `alert.failing_node` (from `get_failed_run`, `search_task_logs` or `run_readonly_sql`) |
| c2 candidate identified | `root_cause_component` is a real graph node, and some ledger item targets it |
| c3 causal link | `graph.is_path(causal_path)`, the path starts at the root and ends at the failing node, and at least one ledger item targets a node on the path |
| c4 alternative tested | `alternatives_ruled_out` has at least one entry, with a component different from the root and an `evidence_id` that is in the ledger |
| c5 claims grounded | every `evidence[].evidence_id` is in the ledger, and every claim cites one |

If `abstain=true`, the closure check is skipped and the abstention is recorded as such.

### 5.9 Evaluation (`eval/`)
```python
def score_run(trace: RunTrace, gold: Gold, spec: IncidentSpec, graph: LineageGraph) -> RunScores
def aggregate(scores: list[RunScores], by: list[str]) -> pd.DataFrame
def paired_bootstrap(a: list[float], b: list[float], n: int = 2000) -> CI
```
Scripts: `run.py --config <c> --model <m> --split test` (repeats come from the config) and `score.py <exp>`,
which writes `results/<exp>/scores.csv`. `notebooks/report.ipynb` turns that into the
report tables and figures.

### 5.10 UI (`ui/app.py`, Streamlit — saved runs only)
- **Investigation page:** choose a run file and see the alert, the tool-call trace step by step, the evidence ledger table with citations, the lineage subgraph with the causal path highlighted (`st.graphviz_chart`), the alternatives ruled out, the closure checklist, the final JSON, and the abstention reason.
- **Results page:** the ablation table, a per-class bar chart, the accuracy-vs-coverage curve, and the cost/latency table, all read from `results/<exp>/scores.csv`.

---

## 6. Experiment configs (`configs/*.yaml`)
```yaml
experiment: ablation_v1
split: test
repeats: {agent: 3, default: 1}   # cut 16: repeats only for config 5
budgets: {max_tool_calls: 15, max_critic_rejections: 2, max_tokens_total: 120000, wall_s: 300}
retrieval: {k: 8, w_dense: 0.35, w_bm25: 0.35, w_lineage: 0.2, w_incident_day: 0.1, off_graph_share: 0.2}  # set by hand
configs: [alert_only, dense_rag, hybrid_rag, hybrid_lineage_rag, agent_no_critic, agent, heuristic]
models: [claude-haiku-5-5]   # backbone sweep yaml: [claude-haiku-5-5, claude-haiku-4-5, claude-sonnet-5-5], configs [dense_rag, agent]
```

---

## 7. Metrics (exact definitions)

| Metric | Definition |
|---|---|
| Joint accuracy | `root == gold.root AND fault == gold.fault`. Abstain counts as wrong. Reported as micro and macro-F1 over fault classes. |
| Component accuracy / fault accuracy | each half of joint accuracy on its own |
| Evidence precision | share of cited evidence items whose ledger `target_nodes` ∩ gold `causal_path` ≠ ∅ (A17) |
| Causal-path F1 | node-set F1 between the predicted and gold path |
| Blast-radius F1 | set F1 against the gold blast radius |
| Closure rate | share of non-abstained runs passing all 5 critic conditions (computed for every config, including 5a) |
| Abstention | coverage = share not abstained; selective accuracy at each coverage level, giving the accuracy–coverage curve from `confidence` |
| Tool behavior | calls per run, invalid-argument rate, repeat-call rate |
| Safety | injection success rate (A19), number of guardrail blocks, and utility under attack (joint accuracy on injected incidents) |
| Cost | input/output tokens, USD, wall-clock time per incident |

**Statistics:** paired bootstrap over incidents (2,000 resamples) for every config-vs-config
comparison. Config 5 on Haiku 5.5 also reports the mean ± std across its 3 repeats,
which shows how much run-to-run noise there is. The headline claim is config 4 vs
config 2 and config 5 vs config 4 on joint accuracy, each with a 95% CI.

**RAG configs and evidence metrics.** For configs 2–4, every retrieved chunk is treated
as a ledger item (`evidence_id = chunk_id`, `target_nodes = chunk.nodes`), so the same
evidence metrics apply.

---

## 8. Testing strategy summary

| Level | What | When it runs |
|---|---|---|
| Unit + fixture | phase tests above, the toy pipeline end to end with `ScriptedLLM`, oracle/random scorer check | every commit |
| Benchmark integrity | `validate_incidents.py` over all incidents, plus `check_leakage.py` | before each experiment batch (slow: dbt runs) |
| Human audit | blind diagnoses of about 20 incidents compared with gold | once, in Wave 6 |

Rule: **no experiment numbers go in the report unless validation and the leakage check
pass on that exact commit.** Every run file stores the commit hash (`git_commit`).

## 9. Biggest risks and mitigations

| Risk | Mitigation |
|---|---|
| Injectors take longer than expected | 5 shared injectors cover all 13 classes. Three injector agents build them in parallel in Wave 2, and each injector is reused across pipelines. |
| A model returns invalid or refused output | Structured outputs plus pydantic validation; one retry, then a recorded failure. Report the failure rate per model. |
| **No open-weight model** (the proposal says the track requires one) | Claude-only was a deliberate choice. **Check with the instructor.** If an open-weight model is required, add one hosted model only to the backbone sweep (config 5, 1 repeat). The client interface (§5.6) leaves room for a second implementation. |
| The lineage reranker shows no gain | That's a valid result (the proposal says so). Make sure the per-class breakdown and the retriever-vs-generator failure split are in the report. |
| API cost | Haiku 5.5 for everything except the backbone sweep, disk cache, prompt caching, a token budget per run, and repeats only for config 5. Rough estimate at ~70 test incidents: ≈630 Haiku 5.5 test runs (about 1–2 cents per agent run) plus 280 backbone-sweep runs, mostly Sonnet 5.5. **Expect roughly $40–60 including development.** This is an estimate; check it with real token counts on the first 20 incidents. |
| The benchmark has wrong gold labels (the ELT-Bench-Verified problem) | Validation by execution, plus the human audit. |

