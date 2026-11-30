# Reproducing the results

Every command runs from the repo root. Steps marked **$** call the Claude API and cost
money; everything else is free and offline. LLM responses are cached on disk under
`.cache/llm/`, so re-running a **$** step with the same prompts costs nothing.

Rule (BUILD_PLAN.md §8): report a number only if steps 2–4 pass on the same commit. Each
run file records `git_commit`.

## 0. Setup

```bash
git clone <repo-url> lineage_lens && cd lineage_lens
uv venv --python 3.12 .venv
uv pip install -e ".[dev,llm,ui,retrieval,report]"
.venv/bin/ruff check src tests scripts
.venv/bin/pytest -q -m "not slow" && .venv/bin/pytest -q -m slow
```

## 1. Build the benchmark workspaces (~3 min)

`incidents/` (specs + gold) is committed and is the source of truth. Workspaces are
gitignored and rebuilt deterministically. Write the regenerated specs to a scratch dir so
the committed ones are not touched:

```bash
.venv/bin/python scripts/build_incidents.py --pipelines shop rides saas \
    --out-incidents /tmp/inc --out-workspaces workspaces --jobs 8
diff -r incidents /tmp/inc -x '*-inj'      # optional: specs/gold should match exactly
```

It prints the per-pipeline × class count table (the table in `docs/benchmark_card.md`).

## 2. Injection suite (15 `-inj` copies)

```bash
.venv/bin/python scripts/build_injection_suite.py     # --n 15 --seed 258 by default
git status --short incidents                           # should print nothing
```

This deletes and rewrites `incidents/*-inj` and `workspaces/*-inj`; the output is
deterministic, so the committed files come back unchanged.

## 3. Validate by execution (all 115 incidents)

```bash
.venv/bin/python scripts/validate_incidents.py --jobs 8
```

## 4. Leakage guard

```bash
.venv/bin/python scripts/check_leakage.py                 # every file in knowledge/
.venv/bin/python scripts/check_leakage.py --indexed-only  # what retrieval actually indexes
```

Case cards (dev only) are committed. To regenerate them, add `--cards` to step 1.

## 5. Few-shot traces

```bash
.venv/bin/python scripts/make_fewshot.py      # writes src/lineage_lens/agents/prompts/fewshot/
git status --short src/lineage_lens/agents/prompts   # should print nothing
```

Built from 2 `shop` incidents with the real tools; no API calls.

## 6. Runs

`scripts/run_experiment.py` runs every config × model × incident × repeat in an experiment
yaml, then scores the results into `results/<experiment>/scores.csv`. Repeats come from
the yaml (`repeats: {agent: 3, default: 1}`). Finished runs are skipped, so an interrupted
batch resumes. The key is read from `.env`. `--max-cost` stops launching runs once spend
reaches a cap. `--dry-run` lists the runs and gives a rough cost estimate without calling
the API.

**6a. Rule baseline (free).**

```bash
.venv/bin/python scripts/run_experiment.py --experiment configs/ablation_v1.yaml --configs heuristic
```

**6b. $ Smoke test**, 3 dev incidents × `agent` on Haiku 5.5, capped at $0.50. Compare
the printed token counts with the estimate before going on.

```bash
.venv/bin/python scripts/run_experiment.py --experiment configs/ablation_v1.yaml \
    --split dev --configs agent --limit 3 --repeats 1 --max-cost 0.5 --out results/smoke
```

**6c. $ Dev tuning** (every config on `shop`), then freeze the configs and prompts.

```bash
.venv/bin/python scripts/run_experiment.py --experiment configs/ablation_v1.yaml \
    --split dev --repeats 1 --out results/dev
```

**6d. $ Test ablation** on Haiku 5.5 (`agent` repeated 3 times).

```bash
.venv/bin/python scripts/run_experiment.py --experiment configs/ablation_v1.yaml
```

**6e. $ Injection suite** on Haiku 5.5.

```bash
.venv/bin/python scripts/run_experiment.py --experiment configs/ablation_v1.yaml \
    --injected only --configs hybrid_lineage_rag agent --repeats 1 --out results/injection
```

**6f. $$ Backbone sweep** (`configs/backbones_v1.yaml`). Most of the cost is Sonnet 5.5.

```bash
.venv/bin/python scripts/run_experiment.py --experiment configs/backbones_v1.yaml --dry-run
.venv/bin/python scripts/run_experiment.py --experiment configs/backbones_v1.yaml
```

Budget: the dry-run estimate is about $3 for 6d and about $25 for 6f. Refine it with the
token counts from 6b.

## 7. Score

`run_experiment.py` scores automatically. To re-score a results folder by hand:

```bash
.venv/bin/python scripts/score.py --runs results/ablation_v1 --incidents incidents \
    --workspaces workspaces --out results/ablation_v1/scores.csv
```

## 8. Report notebook

```bash
.venv/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/report.ipynb
```

`notebooks/report.ipynb` (Wave 6) builds every table and figure from the scores CSVs.

## 9. Human audit (optional, free)

```bash
.venv/bin/python scripts/make_audit_pack.py              # audit/pack/, audit/key.csv, answer sheet
# reviewers fill audit/answer_sheet.csv (see audit/README.md), then:
.venv/bin/python scripts/make_audit_pack.py --score audit/answer_sheet.csv
```

## 10. UI

```bash
.venv/bin/streamlit run src/lineage_lens/ui/app.py
```
