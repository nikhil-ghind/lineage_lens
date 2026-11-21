"""Tune retrieval weights on the DEV split by end-task accuracy of the development model (decision D11).

    uv run python -m eval.tune_endtask [--model qwen3.5:9b]

Two stages, so the grid stays small enough for a local 9B model:
  1. config 3 (hybrid): dense/BM25 balance (a, b) over HYBRID_GRID
  2. config 4 (rerank): a and b fixed to stage 1's choice, lineage and temporal (c, d) over
     RERANK_GRID x RERANK_GRID; (0, 0) is included, so the tuning can choose "no lineage"

Each grid point runs the single-call diagnosis on all 10 dev cases. Selection order:
joint top-1, then joint top-3, then retrieval recall@5, then the smallest total weight
(the simplest setting). The test split is never read. Every point's outcomes are kept
under runs/tune_endtask/<timestamp>/ and the chosen weights go to retrieval/weights.json.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
from datetime import datetime, timezone
from pathlib import Path

from agent import configs
from benchmark.build_corpus import load_splits
from benchmark.casework import CASES_DIR
from eval.run import RUNS, snapshot
from eval.scorer import score
from llm.client import LLMClient
from retrieval.hybrid import MAX_INCIDENTS, WEIGHTS_PATH, Weights
from tools.env import CaseEnv

HYBRID_GRID = [(1.0, 0.0), (0.75, 0.25), (0.5, 0.5), (0.25, 0.75), (0.0, 1.0)]
RERANK_GRID = (0.0, 0.25, 0.5, 1.0)
SUMMARY_KEYS = ("joint_top1", "joint_top3", "recall_at_k", "root_doc_hit", "coverage", "fault_type_macro_f1")


def evaluate(config: str, w: Weights | None, dev: list[str], llm, log) -> dict:
    rows = []
    for cid in dev:
        env = CaseEnv(CASES_DIR / cid / "visible")
        rows.append(dataclasses.asdict(configs.run_single_call(config, env, cid, llm, weights=w)))
    s = score(rows)["summary"]
    point = {"config": config, "weights": None if w is None else w.__dict__, **{k: s[k] for k in SUMMARY_KEYS}}
    log.write(json.dumps({**point, "outcomes": rows}, default=str) + "\n")
    log.flush()
    print(f"  {config} {point['weights']} top1={s['joint_top1']:.2f} top3={s['joint_top3']:.2f} "
          f"recall={s['recall_at_k']:.3f}", flush=True)
    return point


def best(points: list[dict]) -> dict:
    return sorted(points, key=lambda p: (-p["joint_top1"], -p["joint_top3"], -(p["recall_at_k"] or 0),
                                         sum(p["weights"].values()), tuple(p["weights"].values())))[0]


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="qwen3.5:9b")
    args = ap.parse_args(argv)
    dev = load_splits()["dev"]
    llm = LLMClient("ollama", args.model, thinking=None, timeout_s=300)
    out_dir = RUNS / "tune_endtask" / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S}"
    out_dir.mkdir(parents=True)
    (out_dir / "config.json").write_text(json.dumps(snapshot("4_rerank", dev, llm), indent=2, default=str) + "\n")
    with (out_dir / "grid.jsonl").open("w") as log:
        print("dense (fixed weights 1, 0, 0, 0)")
        dense = evaluate("2_dense", Weights(1, 0, 0, 0), dev, llm, log)
        print("stage 1: hybrid")
        hybrid_pts = [evaluate("3_hybrid", Weights(a, b, 0, 0), dev, llm, log) for a, b in HYBRID_GRID]
        h = best(hybrid_pts)
        a, b = h["weights"]["dense"], h["weights"]["bm25"]
        print(f"stage 2: rerank with dense={a} bm25={b}")
        rerank_pts = [evaluate("4_rerank", Weights(a, b, c, d), dev, llm, log) for c in RERANK_GRID for d in RERANK_GRID]
        r = best(rerank_pts)

    def entry(p, grid=None):
        e = {"weights": p["weights"], "dev": {k: p[k] for k in SUMMARY_KEYS}}
        if grid is not None:
            e["grid"] = [{k: v for k, v in g.items() if k != "config"} for g in grid]
        return e

    out = {
        "tuned_on": "dev", "dev_cases": dev, "objective": "end-task: joint_top1, then joint_top3, then recall@5, then simplicity",
        "model": f"ollama:{args.model}", "thinking": "off", "k": configs.K, "off_graph_slots": configs.OFF_GRAPH_SLOTS,
        "max_incidents": MAX_INCIDENTS, "run_dir": str(out_dir.relative_to(RUNS.parent)),
        "dense": entry(dense), "hybrid": entry(h, hybrid_pts), "rerank": entry(r, rerank_pts),
    }
    WEIGHTS_PATH.write_text(json.dumps(out, indent=1) + "\n")
    for name in ("dense", "hybrid", "rerank"):
        print(f"{name:7s} weights={out[name]['weights']} dev={out[name]['dev']}")


if __name__ == "__main__":
    main()
