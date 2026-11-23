"""Qwen stability repeat (Phase 8): rerun Qwen configs 4, 5b and 5c on a stratified test subset,
3 times, with the prompt cache bypassed, to measure run-to-run variation of the frozen setup.

    uv run python -m scripts.qwen_stability

Subset rule (fixed before looking at repeat outcomes): one test case per fault type, the lowest
numbered case of that type, alternating topology (ad_events, subscriptions, ...) over the fault
types in alphabetical order. The cache is bypassed by giving every repeat its own empty cache
directory; no frozen source file changes, so each run still passes the freeze check (--frozen).

This file lives outside the hashed packages on purpose: adding it does not change the freeze.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from benchmark.build_corpus import load_splits
from benchmark.casework import CASES_DIR, load_label
from eval import freeze
from eval.run import RUNS, run
from llm.client import LLMClient

CONFIGS = ["4_rerank", "5b_checker", "5c_critic"]
REPEATS = 3
TOPOLOGIES = ["ad_events", "subscriptions"]
CACHE_ROOT = RUNS / "stability_cache"


def stratified_subset() -> list[str]:
    test = sorted(load_splits()["test"], key=lambda c: (c.rsplit("_c", 1)[0], int(c.rsplit("_c", 1)[1])))
    by_type: dict[str, dict[str, list[str]]] = {}
    for cid in test:
        ft = load_label(CASES_DIR / cid).fault_type
        by_type.setdefault(ft, {}).setdefault(cid.rsplit("_c", 1)[0], []).append(cid)
    picked = []
    for i, ft in enumerate(sorted(by_type)):
        topo = TOPOLOGIES[i % len(TOPOLOGIES)]
        picked.append(by_type[ft][topo][0])
    return picked


def client(cache_dir: Path) -> LLMClient:
    m = freeze.model_for("ollama", "qwen3.5:9b")
    return LLMClient(m["backend"], m["model"], thinking=m["thinking"], temperature=m["temperature"], seed=m["seed"],
                     max_output_tokens=m["max_output_tokens"], timeout_s=600, num_ctx=m["num_ctx"],
                     cache_dir=cache_dir)


def main() -> None:
    cases = stratified_subset()
    print("subset:", cases)
    out = []
    for r in range(1, REPEATS + 1):
        cache = CACHE_ROOT / f"r{r}"
        if cache.exists():
            shutil.rmtree(cache)  # every repeat starts from an empty cache
        for config in CONFIGS:
            d = run(config, cases, client(cache), tag=f"stability_r{r}", frozen=True)
            s = json.loads((d / "scores.json").read_text())["summary"]
            out.append({"repeat": r, "config": config, "run": d.name,
                        **{k: s[k] for k in ("joint_top1", "coverage", "selective_accuracy")}})
            print(out[-1], flush=True)
    (RUNS / "stability_index.json").write_text(json.dumps({"cases": cases, "runs": out}, indent=1) + "\n")


if __name__ == "__main__":
    main()
