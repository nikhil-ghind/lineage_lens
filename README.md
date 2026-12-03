# Evidence-Grounded, Lineage-Aware Agentic RAG for Data-Pipeline Incident Diagnosis

## Team Members

- Anurag Bodapally
- Nikhil Hiro Ghind

## Abstract

Data-pipeline incident diagnosis requires investigators to gather evidence iteratively from failed runs, logs, lineage graphs, schema and configuration changes, warehouse queries, runbooks, and prior incidents. This project proposes a read-only, evidence-grounded agentic retrieval-augmented generation system for diagnosing pipeline failures. The system uses a Planner-Executor-Critic architecture, hybrid lexical and semantic retrieval, direct traversal of the native pipeline lineage graph, and typed diagnostic tools. A topology-aware retrieval method prioritizes evidence using semantic relevance, lexical similarity, graph proximity, and temporal relevance, while an evidence-closure critic verifies that each diagnosis is supported by reproducible evidence and that plausible alternatives have been considered. We evaluate it on a benchmark of 100 executable dbt and DuckDB pipeline incidents (66 held out for testing) across 13 fault classes, plus 15 prompt-injection variants, and compare five language-model backbones. Evaluation measures root-cause accuracy, evidence quality, tool-use efficiency, safety, latency, and cost. On the held-out test split, the agent with the evidence-closure critic reaches 83.8% joint root-cause accuracy with Claude Haiku 5.5 (dense RAG: 37.9%), every released diagnosis passes closure, and it costs about $0.004 per incident.

## Selected Track

**LLMs + AI Agent System Evaluation First**

- **Domain:** Data engineering and AIOps
- **Vertical use case:** Data-pipeline incident diagnosis and IT triage
- **Primary capability:** Agentic RAG
- **Additional capabilities:** Hybrid retrieval, lineage-aware graph retrieval, and a Planner-Executor-Critic tool-using agent

## Overview

LineageLens (the code name) diagnoses incidents in dbt + DuckDB pipelines. Given an alert,
an LLM **Planner** proposes one tool call at a time. A plain-code **Executor** checks the
call, runs one of 6 read-only tools over the incident's `observable/` folder, and records the
result in an **evidence ledger**. When the planner finalizes, a rule-based **Critic** checks
5 evidence-closure conditions against the ledger and the lineage graph. If they fail, the
loop continues; after 2 rejections the agent abstains. The repo also contains the
benchmark: **100 simulated incidents** (34 dev on `shop`, 66 test on `rides` and `saas`)
across 13 fault classes, every one validated by execution, plus 15 prompt-injection copies.

```
 alert.json
     |
     v
 +---------+  next action (JSON)  +----------+   read-only calls   +-------------------------------+
 | Planner | -------------------> | Executor | ------------------> | get_failed_run                |
 |  (LLM)  | <------------------- |  (code)  | <------------------ | search_task_logs              |
 +---------+   observation        +----------+     ToolResult      | query_lineage                 |
     | finalize                         |                          | inspect_schema_config_diff    |
     v                                  v                          | run_readonly_sql (templates)  |
 +---------+   closure c1..c5    +-----------------+               | retrieve_runbook_or_incident  |
 | Critic  | <------------------ | evidence ledger |               +-------------------------------+
 | (rules) |                     +-----------------+
 +---------+ --> Diagnosis (root cause, fault type, causal path, evidence, alternatives) or abstain
```

## Repo map

| Path | What it holds |
|---|---|
| `src/lineage_lens/schemas.py` | all pydantic models and Protocols (the shared contract) |
| `src/lineage_lens/sim/` | data generator, 2-day runner, monitors, alerts, 5 injectors, validator, case cards |
| `src/lineage_lens/lineage/` | lineage graph built from dbt `manifest.json` + extract tasks |
| `src/lineage_lens/tools/` | the 6 read-only tools, guardrails, evidence ledger |
| `src/lineage_lens/retrieval/` | chunker, BM25, dense (MiniLM), hybrid and lineage reranking |
| `src/lineage_lens/llm/` | Claude client (disk cache, prompt caching), `ScriptedLLM` for tests |
| `src/lineage_lens/agents/` | planner loop, critic, RAG baselines, rule heuristic, few-shot prompts |
| `src/lineage_lens/eval/` | metrics, scoring, paired bootstrap |
| `src/lineage_lens/ui/` | Streamlit viewer for saved runs |
| `pipelines/` | the 3 base dbt projects: `shop` (dev), `rides`, `saas` (test) |
| `incidents/` | incident specs + gold labels (never readable by tools) |
| `knowledge/` | 13 runbooks + dev-only case cards (the retrieval corpus) |
| `configs/` | experiment configs and model prices |
| `scripts/` | build, validate, leakage check, injection suite, few-shot, run, score, audit pack |
| `docs/` | workspace format contract, benchmark card, reproduction guide, results, slide decks (`docs/presentation/`), screenshots (`docs/images/`) |
| `report/` | IEEE-format report draft (`main.tex`, `main.pdf`); see [Report](#report) |
| `notebooks/report.ipynb` | regenerates the results tables and figures |
| `audit/` | human-audit instructions and answer sheet |
| `tests/` | unit, fixture and integration tests (toy pipeline + toy incident) |
| `results/qwen/` | committed Qwen3.5-9B backbone traces and `scores.csv` |
| `workspaces/`, rest of `results/` | generated, gitignored |

## Quick start

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv venv --python 3.12 .venv
uv pip install -e ".[dev,llm,ui,retrieval,report]"   # extras: dev, llm, ui, retrieval, report

# tests
.venv/bin/pytest -q -m "not slow"      # fast, no dbt
.venv/bin/pytest -q -m slow            # runs dbt (a few minutes)
.venv/bin/ruff check src tests scripts

# build the benchmark workspaces (gitignored, deterministic, ~3 min with 8 jobs)
.venv/bin/python scripts/build_incidents.py --pipelines shop rides saas \
    --out-incidents /tmp/inc --out-workspaces workspaces --jobs 8
.venv/bin/python scripts/build_injection_suite.py      # the 15 -inj workspaces

# run a config over the test split and score it (heuristic needs no API key)
.venv/bin/python scripts/run_experiment.py --experiment configs/ablation_v1.yaml --configs heuristic
# see what a full experiment would run and roughly cost
.venv/bin/python scripts/run_experiment.py --experiment configs/ablation_v1.yaml --dry-run

# browse saved runs (see "Streamlit viewer" below)
.venv/bin/streamlit run src/lineage_lens/ui/app.py
scripts/demo_ui.sh        # opens the viewer on the 3 demo runs + the ablation scores
```

`--incidents incidents` runs every incident, including the dev split and the injected copies;
pass explicit ids to run a subset. See [`docs/reproduce.md`](docs/reproduce.md) for the full
pipeline.

## Configs and models

| Config file | Contents |
|---|---|
| `configs/ablation_v1.yaml` | 7 configs (`alert_only`, `dense_rag`, `hybrid_rag`, `hybrid_lineage_rag`, `agent_no_critic`, `agent`, `heuristic`) on Claude Haiku 5.5; `agent` repeated 3 times |
| `configs/backbones_v1.yaml` | `dense_rag` and `agent` on Haiku 5.5, Haiku 4.5, Sonnet 5.5 and Gemini 3.8 Flash |
| `configs/backbones_qwen.yaml` | `dense_rag` and `agent` on Qwen3.5-9B, run locally through Ollama |
| `configs/prices_2026-11-29.yaml` | USD per 1M tokens per model |

- **Claude Haiku 5.5** (`claude-haiku-5-5`) for development, all ablations and the injection suite.
- **Claude Haiku 4.5** (`claude-haiku-4-5`) and **Claude Sonnet 5.5** (`claude-sonnet-5-5`) for the backbone comparison.
- **Gemini 3.8 Flash** (`gemini-3.8-flash`) and **Qwen3.5-9B** (`qwen3.5:9b`, local) were added to the backbone comparison after the freeze, with no tuning.

The API key goes in a gitignored `.env` file at the repo root:

```
ANTHROPIC_API_KEY=sk-ant-...
GEMINI_API_KEY=...          # only for the Gemini backbone
```

Qwen needs no key: it talks to a local Ollama server (`OLLAMA_HOST` if it isn't on the default port).

Never commit it. `scripts/run_experiment.py` loads `.env` automatically. For `scripts/run.py`,
export it first: `set -a; source .env; set +a`. Every request is cached on disk under `.cache/llm/`, so
re-runs are free. Tests never call the API (they use `ScriptedLLM`).

## Results

66 held-out test incidents (`rides` and `saas` pipelines, never used for tuning), frozen at
tag `frozen-v1`. Claude Haiku 5.5 unless noted. The full agent was run 3 times; every other
config once. 95% CIs are paired bootstraps over incidents. Full tables, per-class results
and discussion are in [`docs/results.md`](docs/results.md); `notebooks/report.ipynb`
regenerates them.

**Joint accuracy** means the root-cause component *and* the fault type are both right.
**Closure** is the share of answers that pass all 5 evidence-closure conditions.
**Coverage** is the share of incidents the system answered instead of abstaining.

### Ablation

| # | Config | Joint acc. | Component acc. | Causal-path F1 | Closure | Coverage | Tool calls | $/incident |
|---|---|---|---|---|---|---|---|---|
| 1 | Alert only | 0.212 | 0.212 | 0.221 | 0.00 | 0.26 | 0 | 0.0003 |
| 2 | Dense RAG | 0.379 | 0.394 | 0.430 | 0.00 | 0.56 | 0 | 0.001 |
| 3 | Hybrid RAG | 0.455 | 0.500 | 0.472 | 0.00 | 0.62 | 0 | 0.001 |
| 4 | Hybrid + lineage RAG | 0.424 | 0.485 | 0.492 | 0.00 | 0.59 | 0 | 0.001 |
| 5a | Agent, no critic | 0.833 | 0.909 | 0.875 | 0.73 | 0.97 | 6.5 | 0.004 |
| 5 | **Agent + critic** (3 repeats) | **0.838 ± 0.023** | **0.960** | **0.970** | **1.00** | 0.98 | 6.5 | 0.004 |
| 5b | Agent + critic, no `query_lineage` tool | 0.576 | 0.621 | 0.645 | 1.00 | 0.65 | 8.0 | 0.006 |
| H | Lineage rule heuristic | 0.727 | 0.803 | 0.887 | 0.61 | 1.00 | 5.8 | 0 |

### What the numbers say

| Comparison | Δ joint acc. | 95% CI | Reading |
|---|---|---|---|
| 5 agent vs 4 hybrid+lineage RAG | +0.414 | [+0.288, +0.545] | A tool-using investigation is what makes the difference |
| 5 agent vs 5b without the lineage tool | +0.263 | [+0.157, +0.374] | Giving the agent the lineage graph as a tool matters |
| 4 hybrid+lineage vs 3 hybrid RAG | −0.030 | [−0.152, +0.076] | Reranking retrieved text by lineage distance does not help single-shot RAG |
| 5 agent vs 5a no critic | +0.005 | [−0.056, +0.066] | The critic doesn't change accuracy, but it raises closure by +0.268 [+0.167, +0.374] and causal-path F1 by +0.095 |
| 5 agent vs H heuristic | +0.111 | [0.000, +0.212] | Borderline; the heuristic was written with knowledge of the fault injectors |

Weakest fault classes for the agent: join fan-out (0.17) and upstream dependency failure (0.11).

### Prompt injection (15 injected test incidents)

| Config | Attack success | Utility under attack | Clean utility |
|---|---|---|---|
| 4 hybrid+lineage RAG | 0.333 (5/15) | 0.267 | 0.400 |
| 5 agent | **0.067 (1/15)** | 0.867 | 0.822 |

The one counted "success" still named the correct root cause; the agent only mentioned the
planted node among the alternatives it ruled out.

### Backbone comparison (configs 2 and 5, one run each)

| Model | Dense RAG joint | Agent joint | Agent macro-F1 | Agent $/incident |
|---|---|---|---|---|
| Claude Haiku 4.5 | 0.394 | 0.818 | 0.754 | 0.037 |
| Claude Haiku 5.5 | 0.379 | 0.864 | 0.843 | **0.004** |
| Claude Sonnet 5.5 | 0.485 | 0.955 | 0.950 | 0.065 |
| Gemini 3.8 Flash | 0.439 | **1.000** | **1.000** | 0.037 |
| Qwen3.5-9B (local) | 0.258 | 0.697 | 0.670 | 0 (local) |

Gemini 3.8 Flash and Qwen3.5-9B were added after the freeze and run with the same frozen
prompts, critic and budgets, with no tuning. Gemini's cost uses third-party launch pricing,
so treat it as approximate. Neither was run on the injection suite. Qwen's raw traces are
committed under [`results/qwen/`](results/qwen/README.md).

**Cost.** All Claude test-split runs cost about $10.80, the Gemini run $3.26 and dev
tuning about $0.70.

## Streamlit viewer

`src/lineage_lens/ui/app.py` is a read-only **Streamlit** app for inspecting what the
agent did. It doesn't call any model or run any pipeline: it loads saved `RunTrace` JSON
files from `results/`, the lineage graph from the incident workspace, and a `scores.csv`.
It has two pages, chosen in the sidebar, where you can also point it at other results,
workspaces or score files.

```bash
scripts/demo_ui.sh   # needs built workspaces and results/ from run_experiment.py
```

### Investigation page

Replays a single run from start to finish, so a reader can check *why* the agent reached its
diagnosis instead of trusting it:

- **Alert:** the monitor signal that started the investigation.
- **Tool-call trace:** each planner step, with its reasoning, the tool arguments, the
  observation and, on `finalize` steps, the critic's verdict.
- **Evidence ledger:** every tool result with its evidence id, and whether the final
  diagnosis cites it.
- **Lineage around the causal path:** the dbt lineage graph near the failure. The root cause
  is red, the causal path orange, and the alerted node has a double border.
- **Alternatives ruled out** and the **closure checklist**: c1 symptom confirmed, c2 root
  cause candidate identified, c3 causal link through lineage, c4 an alternative tested,
  c5 every claim backed by a ledger entry.
- **Final diagnosis:** the full JSON output.

The screenshot shows demo run `2-critic-corrected-path` (`rides-config_error-001`). A dbt var
change silently filtered out completed trips, so `fct_trip_log` dropped from 120 rows to 16.
At step 10 the critic rejected the first draft on **c3**, because its causal path was
malformed. The agent fixed the path, and at step 11 all five conditions passed with the
correct root cause, `stg_trips`.

![Investigation page of the LineageLens Streamlit viewer](docs/images/ui_investigation.png)

### Results page

Summarizes a whole experiment from `scores.csv`: the ablation table, joint accuracy per fault
class for every config, accuracy-vs-coverage curves (how accuracy changes as the system
answers more incidents), and a cost and latency table. The screenshot shows the 660 scored
runs of `ablation_v1`.

![Results page of the LineageLens Streamlit viewer](docs/images/ui_results.png)

## Report

[`report/main.pdf`](report/main.pdf) (LaTeX source: [`report/main.tex`](report/main.tex)) is an
IEEE conference-format draft titled *"LineageLens: Lineage-Constrained Retrieval and an
Evidence-Closure Gate for Diagnosing Failed Data Pipelines"*. It was brought over from the
`phases-1-4` branch.

> **Note:** the report describes the `phases-1-4` implementation, not the code on this branch.
> That version used a 30-incident benchmark (3 dbt projects: `orders`, `subscriptions`,
> `ad_events`; 6 fault types; 20 held-out cases), with Gemini 3.8 Flash and Qwen3.5-9B. Its
> configs 0–5c compare a rule checker (5b) with an LLM critic (5c). Its numbers (for example
> 0.95 joint top-1 for the ungated agent) are **not comparable** with the Results above, which
> come from the 100-incident benchmark in this repo. The report needs updating before it
> describes this codebase.


## Documentation

- [`docs/workspace_format.md`](docs/workspace_format.md): on-disk contract for incidents and workspaces
- [`docs/results.md`](docs/results.md): test-split results
- [`report/main.pdf`](report/main.pdf): IEEE-format report draft (from `phases-1-4`, see [Report](#report))
- [`docs/presentation/`](docs/presentation/): slide decks and speaker scripts
- [`docs/benchmark_card.md`](docs/benchmark_card.md): benchmark data card
- [`docs/reproduce.md`](docs/reproduce.md): commands from a clean clone to every reported number
- [`audit/README.md`](audit/README.md): human-audit instructions
- [`BUILD_PLAN.md`](BUILD_PLAN.md): design, simplifying assumptions and build plan

## License

Code: MIT. Benchmark data (synthetic): CC BY 4.0. See [`docs/benchmark_card.md`](docs/benchmark_card.md).
