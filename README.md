# Evidence-Grounded, Lineage-Aware Agentic RAG for Data-Pipeline Incident Diagnosis

## Team Members

- Anurag Bodapally
- Nikhil Hiro Ghind

## Abstract

Data-pipeline incident diagnosis requires investigators to gather evidence iteratively from failed runs, logs, lineage graphs, schema and configuration changes, warehouse queries, runbooks, and prior incidents. This project proposes a read-only, evidence-grounded agentic retrieval-augmented generation system for diagnosing pipeline failures. The system uses a Planner-Executor-Critic architecture, hybrid lexical and semantic retrieval, direct traversal of the native pipeline lineage graph, and typed diagnostic tools. A topology-aware retrieval method prioritizes evidence using semantic relevance, lexical similarity, graph proximity, and temporal relevance, while an evidence-closure critic verifies that each diagnosis is supported by reproducible evidence and that plausible alternatives have been considered. The system will be evaluated on at least 60 executable dbt and DuckDB pipeline incidents and compared across multiple language-model backbones. Evaluation will measure root-cause accuracy, evidence quality, tool-use efficiency, safety, latency, and cost.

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
| `docs/` | workspace format contract, benchmark card, reproduction guide |
| `audit/` | human-audit instructions and answer sheet |
| `tests/` | unit, fixture and integration tests (toy pipeline + toy incident) |
| `workspaces/`, `results/` | generated, gitignored |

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

# browse saved runs
.venv/bin/streamlit run src/lineage_lens/ui/app.py
```

`--incidents incidents` runs every incident, including the dev split and the injected copies;
pass explicit ids to run a subset. See [`docs/reproduce.md`](docs/reproduce.md) for the full
pipeline.

## Configs and models

| Config file | Contents |
|---|---|
| `configs/ablation_v1.yaml` | 7 configs (`alert_only`, `dense_rag`, `hybrid_rag`, `hybrid_lineage_rag`, `agent_no_critic`, `agent`, `heuristic`) on Claude Haiku 5.5; `agent` repeated 3 times |
| `configs/backbones_v1.yaml` | `dense_rag` and `agent` on Haiku 5.5, Haiku 4.5 and Sonnet 5.5 |
| `configs/prices_2026-11-29.yaml` | USD per 1M tokens per model |

- **Claude Haiku 5.5** (`claude-haiku-5-5`) for development, all ablations and the injection suite.
- **Claude Haiku 4.5** (`claude-haiku-4-5`) and **Claude Sonnet 5.5** (`claude-sonnet-5-5`) for the backbone comparison.

The API key goes in a gitignored `.env` file at the repo root:

```
ANTHROPIC_API_KEY=sk-ant-...
```

Never commit it. `scripts/run_experiment.py` loads `.env` automatically. For `scripts/run.py`,
export it first: `set -a; source .env; set +a`. Every request is cached on disk under `.cache/llm/`, so
re-runs are free. Tests never call the API (they use `ScriptedLLM`).

## Results

See [docs/results.md](docs/results.md). Headline (66 held-out test incidents, Claude Haiku 5.5): the agent with the evidence-closure critic reaches **83.8% joint root-cause accuracy** (vs 37.9% dense RAG, 42.4% hybrid+lineage RAG, 72.7% rule heuristic), with 100% closure and 6.7% prompt-injection success, at about $0.004 per incident.


## Documentation

- [`docs/workspace_format.md`](docs/workspace_format.md): on-disk contract for incidents and workspaces
- [`docs/results.md`](docs/results.md): test-split results
- [`docs/benchmark_card.md`](docs/benchmark_card.md): benchmark data card
- [`docs/reproduce.md`](docs/reproduce.md): commands from a clean clone to every reported number
- [`audit/README.md`](audit/README.md): human-audit instructions
- [`BUILD_PLAN.md`](BUILD_PLAN.md): design, simplifying assumptions and build plan

## License

Code: MIT. Benchmark data (synthetic): CC BY 4.0. See [`docs/benchmark_card.md`](docs/benchmark_card.md).
