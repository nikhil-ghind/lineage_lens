"""Tune retrieval weights on the DEV split only, by grid search on recall@k of the relevance labels.

    uv run python -m eval.tune_retrieval

Config 3 (hybrid) tunes dense and BM25 weights. Config 4 (rerank) tunes all four. The
test split is never read here. Writes retrieval/weights.json with the chosen weights,
the dev scores and the full grid, so the choice can be audited.
"""

from __future__ import annotations

import itertools
import json

import numpy as np

from benchmark.build_corpus import load_splits
from benchmark.casework import CASES_DIR, load_label
from retrieval.hybrid import WEIGHTS_PATH, Retriever, Weights, cap_incidents, select_top
from retrieval.query import query_from_alert
from tools.env import CaseEnv

GRID = (0.0, 0.25, 0.5, 1.0)
K = 5
OFF_GRAPH_SLOTS = 2


def case_parts(cid: str) -> dict:
    env = CaseEnv(CASES_DIR / cid / "visible")
    r = Retriever("rerank", Weights(1, 1, 1, 1), env=env, exclude_case=cid, off_graph_slots=OFF_GRAPH_SLOTS)
    ranked = r.rank(query_from_alert(env.alert))
    ids = [x.doc["doc_id"] for x in ranked]
    parts = {k: np.array([x.parts[k] for x in ranked]) for k in ("dense", "bm25", "lineage", "temporal")}
    on_graph = np.array([r.signals.on_graph(x.doc) for x in ranked])
    kinds = [x.doc["kind"] for x in ranked]
    return {"ids": ids, "parts": parts, "on_graph": on_graph, "kinds": kinds, "relevant": set(load_label(CASES_DIR / cid).relevant_doc_ids)}


def evaluate(cases: list[dict], w: Weights, rerank: bool) -> dict:
    recalls, rrs = [], []
    for c in cases:
        p = c["parts"]
        score = w.dense * p["dense"] + w.bm25 * p["bm25"] + w.lineage * p["lineage"] + w.temporal * p["temporal"]
        order = sorted(range(len(score)), key=lambda i: (-score[i], c["ids"][i]))
        order = [order[i] for i in cap_incidents([c["kinds"][j] for j in order])]
        if rerank:
            top = [order[i] for i in select_top([score[j] for j in order], [c["on_graph"][j] for j in order], K, OFF_GRAPH_SLOTS)]
        else:
            top = order[:K]
        got = [c["ids"][i] for i in top]
        recalls.append(len(set(got) & c["relevant"]) / len(c["relevant"]))
        ranks = [i for i, j in enumerate(order, 1) if c["ids"][j] in c["relevant"]]
        rrs.append(1 / ranks[0] if ranks else 0.0)
    return {"recall_at_k": float(np.mean(recalls)), "mrr": float(np.mean(rrs))}


def search(cases, rerank: bool) -> tuple[Weights, dict, list]:
    grid = []
    combos = itertools.product(GRID, GRID, GRID, GRID) if rerank else ((a, b, 0.0, 0.0) for a, b in itertools.product(GRID, GRID))
    for a, b, c, d in combos:
        if a == b == c == d == 0:
            continue
        w = Weights(a, b, c, d)
        grid.append({"weights": w.__dict__, **evaluate(cases, w, rerank)})
    # best recall, then best MRR, then the smallest total weight (simplest), then lexicographic
    grid.sort(key=lambda g: (-g["recall_at_k"], -g["mrr"], sum(g["weights"].values()), tuple(g["weights"].values())))
    return Weights(**grid[0]["weights"]), {k: grid[0][k] for k in ("recall_at_k", "mrr")}, grid


def main() -> None:
    dev = load_splits()["dev"]
    cases = [case_parts(c) for c in dev]
    out = {"tuned_on": "dev", "dev_cases": dev, "k": K, "off_graph_slots": OFF_GRAPH_SLOTS, "grid_values": list(GRID)}
    out["dense"] = {"weights": Weights(1, 0, 0, 0).__dict__, "dev": evaluate(cases, Weights(1, 0, 0, 0), False)}
    for name, rerank in (("hybrid", False), ("rerank", True)):
        w, score, grid = search(cases, rerank)
        out[name] = {"weights": w.__dict__, "dev": score, "grid": grid}
    WEIGHTS_PATH.write_text(json.dumps(out, indent=1) + "\n")
    for name in ("dense", "hybrid", "rerank"):
        print(f"{name:7s} weights={out[name]['weights']} dev={out[name]['dev']}")


if __name__ == "__main__":
    main()
