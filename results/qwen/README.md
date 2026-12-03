# Qwen3.5-9B backbone results (test split)

Raw output of the Qwen3.5-9B backbone run, committed so the deck and report can use it.
The rest of `results/` stays gitignored.

- **Model:** `qwen3.5:9b` via Ollama (local, Q4_K_M, digest `56671c2ab938`), thinking on, seed 258, `num_ctx` 32768.
- **Scaffold:** frozen-v1 prompts, retrieval weights, budgets and critic. Qwen was added after the freeze, with no tuning.
- **Config:** `configs/backbones_qwen.yaml` (a copy of `backbones_v1.yaml` with `models: [qwen3.5:9b]`).
- **Runs:** 66 test incidents (rides, saas) x 2 configs (`dense_rag`, `agent`), repeat 0. 132 runs, 0 errors. Finished 2026-12-02.
- **Layout:** `backbones_qwen/<config>/qwen3.5:9b/<incident_id>__r0.json` (one RunTrace each) and `backbones_qwen/scores.csv` (one row per run, same columns as the other experiments).

## Headline numbers (from scores.csv)

| Config | Joint accuracy | Macro-F1 |
|---|---|---|
| Dense RAG | 0.258 | 0.220 |
| Agent | 0.697 (46/66) | 0.670 |

Agent details: coverage 0.833 (11 abstentions), accuracy on answered 0.836, closure 1.0 on answered,
evidence precision 0.93, 7.0 tool calls and about 82 s per incident. 8 abstentions hit the token or
tool budget, 3 were critic rejections. No run hit the 300 s wall time or the output token limit.

Weak classes: join_fanout 0/4 (all called duplicate_delivery), upstream_dependency_failure 0/6,
stale_incremental 0/4 (all abstained), numeric_type_change 2/5, null_spike 3/5.

## Reproduce

Needs Ollama running locally. Build the workspaces as in `docs/reproduce.md`, then:

```
ollama pull qwen3.5:9b
.venv/bin/python scripts/run_experiment.py --experiment configs/backbones_qwen.yaml \
    --jobs 1 --out results/qwen
```

Note: folder names contain `:` (from the model tag), which Windows checkouts cannot create.
