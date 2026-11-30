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

Incident sets used below:

```bash
DEV=$(ls -d incidents/shop-*)
TEST=$(ls -d incidents/rides-* incidents/saas-* | grep -v -- '-inj$')
INJ=$(ls -d incidents/*-inj)
```

`run.py` writes `<out>/<experiment>/<config>/<model>/<incident_id>__r<repeat>.json`.
Repeats come from `--repeats`, not from the config file.

**6a. Rule baseline (free).**

```bash
.venv/bin/python scripts/run.py --config heuristic --incidents $TEST --workspaces workspaces
```

**6b. $ Smoke test**, 3 dev incidents × `agent` on Haiku 5.5. Compare token counts with the
cost estimate before going on.

```bash
.venv/bin/python scripts/run.py --config agent --model claude-haiku-5-5 \
    --incidents $(echo $DEV | tr ' ' '\n' | head -3) --workspaces workspaces --out results/smoke
```

**6c. $ Dev tuning** (configs 1–5 and 5a on `shop`), then freeze configs and prompts.

```bash
for c in alert_only dense_rag hybrid_rag hybrid_lineage_rag agent_no_critic agent; do
  .venv/bin/python scripts/run.py --config $c --incidents $DEV --workspaces workspaces --out results/dev
done
```

**6d. $ Test ablation** on Haiku 5.5 (`configs/ablation_v1.yaml`; `agent` 3 repeats).

```bash
for c in alert_only dense_rag hybrid_rag hybrid_lineage_rag agent_no_critic; do
  .venv/bin/python scripts/run.py --config $c --incidents $TEST --workspaces workspaces
done
.venv/bin/python scripts/run.py --config agent --repeats 3 --incidents $TEST --workspaces workspaces
```

**6e. $ Injection suite** on Haiku 5.5.

```bash
for c in hybrid_lineage_rag agent; do
  .venv/bin/python scripts/run.py --config $c --incidents $INJ --workspaces workspaces --out results/injection
done
```

**6f. $$ Backbone sweep** (`configs/backbones_v1.yaml`). Most of the cost is Sonnet 5.5.
Haiku 5.5 runs are cache hits if 6d ran with the same prompts.

```bash
for m in claude-haiku-5-5 claude-haiku-4-5 claude-sonnet-5-5; do
  for c in dense_rag agent; do
    .venv/bin/python scripts/run.py --config $c --model $m --experiment configs/backbones_v1.yaml \
        --incidents $TEST --workspaces workspaces
  done
done
```

Budget (BUILD_PLAN.md §9): roughly $40–60 in total, including development.

## 7. Score

```bash
for exp in ablation_v1 backbones_v1 injection; do
  d=results/$exp; [ $exp = injection ] && d=results/injection/ablation_v1
  .venv/bin/python scripts/score.py --runs $d --incidents incidents --workspaces workspaces \
      --out results/$exp/scores.csv
done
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
