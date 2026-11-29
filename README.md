# LineageLens: Lineage-Constrained Retrieval and an Evidence-Closure Gate for Diagnosing Failed Data Pipelines

CMPE 258 Deep Learning, Fall 2026, San Jose State University (Dr. Kaikai Liu)
Team: Anurag Bodapally, Nikhil Hiro Ghind
Track: Option 2, LLMs and AI Agent System (Evaluation-First)

LineageLens is a **read-only** diagnostic agent for failed dbt and DuckDB pipelines. Given a failed run, it investigates with six typed read-only tools and returns a diagnosis (root cause component, fault type, causal path, cited evidence) or abstains. It never writes: SQL runs only through parameterized SELECT templates on a read-only connection.

The project tests two contributions:

1. **Lineage-aware hybrid reranking:** retrieval scored by BM25, dense similarity, lineage proximity to the failing node, and temporal overlap with the failure window.
2. **Evidence-closure gate:** a diagnosis is released only when five conditions hold against an append-only, hash-chained evidence ledger. A deterministic rule checker (5b) is compared with an LLM critic (5c) judging the same conditions.

The report is in [`report/main.pdf`](report/main.pdf) (IEEE conference format, source in `report/main.tex`).

## Benchmark

- 30 executable incidents over 3 dbt projects (`orders`, `subscriptions`, `ad_events`) and 6 fault types: schema drift, null rate spike, duplicate delivery, late or missing partition, join fan-out, configuration error.
- Every case carries two harmless distractor changes, and every case is validated by execution: the broken pipeline fails as intended, the distractors alone pass, the hidden fix repairs it, and the hidden assertions pass.
- Split by topology: dev is `orders` (10 cases, used for tuning); test is `subscriptions` and `ad_events` (20 held-out cases).
- Hidden labels, fixes and assertions live in `benchmark/cases/<id>/hidden/` and never enter the retrieval corpus; automated leak tests check this.

## Configurations and models

| Config | What it is |
|---|---|
| 0 | Heuristic baseline, no LLM |
| 1 | Alert only |
| 2 | Dense retrieval (bge-small-en-v1.5), one LLM call |
| 3 | Hybrid BM25 and dense (tuning gave dense weight 0), one LLM call |
| 4 | Hybrid plus lineage and temporal reranking, one LLM call |
| 5a | Planner and executor agent, no gate |
| 5b | Agent plus deterministic closure checker |
| 5c | Agent plus LLM closure critic |

Gemini 3.8 Flash (Standard tier, thinking low, temperature 0) runs configs 1 to 5c. Qwen3.5-9B (Ollama, Q4_K_M, thinking off, 16,384 token context) runs configs 4, 5b and 5c. Everything is frozen in `eval/frozen_config.json` (manifest sha `a4ffb8fe4f244ea1`).

## Headline results (20 held-out test cases)

| Config | Model | Joint top-1 [95% CI] | Coverage | Acc. when answering |
|---|---|---|---|---|
| 0 baseline | none | 0.35 [0.15, 0.55] | 1.00 | 0.35 |
| 2 dense | Gemini | 0.25 [0.10, 0.45] | 0.30 | 0.83 |
| 3 hybrid | Gemini | 0.45 [0.25, 0.65] | 0.55 | 0.82 |
| 4 rerank | Gemini | 0.45 [0.25, 0.65] | 0.60 | 0.75 |
| 5a agent | Gemini | 0.95 [0.85, 1.00] | 0.95 | 1.00 |
| 5b checker | Gemini | 0.70 [0.50, 0.90] | 0.70 | 1.00 |
| 5c critic | Gemini | 0.85 [0.70, 1.00] | 0.85 | 1.00 |
| 5b checker | Qwen | 0.10 [0.00, 0.25] | 0.30 | 0.33 |
| 5c critic | Qwen | 0.30 [0.10, 0.50] | 0.50 | 0.60 |

- The lineage reranker raised the root cause document hit rate from 0.35 to 0.60 but did not change single-call accuracy.
- Tool use is the largest effect: 5a against 4 is +0.50 (exact McNemar p = 0.002).
- With Gemini the gates never released a wrong answer, but 5a was already right whenever it answered, so the gates cost coverage. They raised evidence recall against the curated labels from 0.49 to 0.74 (checker) and 0.71 (critic).
- No configuration attempted a write.

All tables, with intervals and paired tests, are in [`results/tables.md`](results/tables.md). Every number is generated from run outputs by `eval/report_tables.py`.

## Repository layout

```
benchmark/   dbt projects, fault injectors, distractors, case builder and validator, retrieval corpus builder
  cases/<id>/hidden/    label, fix, assertions, spec (committed)
  cases/<id>/visible/   what the agent sees (generated, not committed; see below)
lineage/     dbt manifest to networkx graph: upstream, downstream, paths, blast radius
tools/       six typed read-only tools, SQL templates, untrusted text handling, hash-chained ledger
retrieval/   BM25, dense, lineage and temporal signals, reranker, tuned weights, corpus
llm/         one client for Gemini and Ollama, prompt-hash cache, cost and budget guard
agent/       configs 1 to 5c, planner and executor loop, closure checker, critic, heuristic baseline
eval/        runner, scorer, freeze manifest, results tables, process and grounding metrics
ui/          static HTML trace viewer
scripts/     Qwen stability repeat
runs/        final run outputs used by the tables (other runs are not committed)
results/     tables.md, tables.json, traces/
report/      IEEE report source and PDF
docs/        citation verification log
tests/       one test file per phase
```

## Setup

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```
uv sync
```

Model calls are only needed to rerun experiments. For Gemini, copy `.env.example` to `.env` (or to `../.env`, outside the repo) and set `GEMINI_API_KEY`. Paid calls are refused unless `LL_ALLOW_PAID=1`. For Qwen, run Ollama locally with `qwen3.5:9b`.

## Reproduce the results without any model call

The case folders the agent reads (`benchmark/cases/<id>/visible/`: logs, manifests and DuckDB warehouses, about 150 MB) are not committed as folders. The exact folders used in every run are committed as one archive. Restore them, then regenerate everything:

```
tar -xzf benchmark/cases_visible.tar.gz            # restores benchmark/cases/*/visible exactly as used in the runs
uv run python -m eval.report_tables               # regenerates results/tables.md and tables.json from runs/
uv run python -m ui.trace_viewer                  # regenerates results/traces/ (open results/traces/index.html)
uv run pytest -m "not slow"                       # full test suite without a local model
```

From a fresh clone this reproduces `results/tables.md` and `results/tables.json` byte for byte.

To check the benchmark itself by execution, rebuild every case from its spec instead:

```
uv run python -m benchmark.build_case --all       # rebuilds every case and validates it by execution
uv run python -m benchmark.validate --all         # re-validates every case
```

A rebuild reproduces every label, data value and query result, but the simulated orchestrator derives log timestamps from dbt's wall clock, so a rebuilt case can differ by one second in its timestamps. The only number this affects is the replay verification rate (Table 11), which hashes tool results that include those timestamps: 1.00 against the archived folders, 0.87 to 0.90 against rebuilt ones. Use the archive to reproduce the reported numbers.

## Rerun an experiment

```
uv run python -m eval.run --config 0_baseline --split test --frozen
uv run python -m eval.run --config 4_rerank --split test --backend ollama --frozen
LL_ALLOW_PAID=1 uv run python -m eval.run --config 5b_checker --split test --backend gemini --frozen
uv run python -m scripts.qwen_stability
```

`--frozen` refuses to run if any prompt, weight, budget, model setting or evaluated source file differs from the freeze manifest. Each run writes a config snapshot, outcomes, ledgers and scores to `runs/<run_id>/`.

## References

The citations used in the report, each checked against its primary source, are listed in [`docs/VERIFICATION_LOG.md`](docs/VERIFICATION_LOG.md).
