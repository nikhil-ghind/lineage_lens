"""Retrievers for the ablation (configs 2 to 4) and for the agent's retrieval tool.

  mode="dense"  : dense cosine only                                   (config 2)
  mode="hybrid" : a*dense + b*bm25                                    (config 3)
  mode="rerank" : a*dense + b*bm25 + c*lineage + d*temporal,          (config 4, contribution 1)
                  keeping at least `off_graph_slots` documents that have no component in
                  this pipeline (runbooks, references, past incidents), so causes outside
                  the lineage graph can still surface.

Dense and BM25 scores are min-max normalized per query. A case's own past-incident card
is never returned (exclude_case), so dev cases cannot retrieve their own answer.

Every mode returns at most MAX_INCIDENTS past-incident cards in its top k (decision D14):
lower-ranked cards are dropped before the top k is taken, so runbooks and component docs
fill the remaining slots. Without the cap the model copied the answers of whichever
incident cards were retrieved.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from retrieval.bm25 import BM25Index
from retrieval.corpus import load_docs
from retrieval.dense import DenseIndex
from retrieval.signals import CaseSignals

WEIGHTS_PATH = Path(__file__).resolve().parent / "weights.json"
MAX_INCIDENTS = 1


def cap_incidents(kinds: list[str], max_incidents: int = MAX_INCIDENTS) -> list[int]:
    """Positions (in ranked order) to keep: all non-incident docs, and the first max_incidents incidents."""
    keep, n = [], 0
    for i, kind in enumerate(kinds):
        if kind == "incident":
            n += 1
            if n > max_incidents:
                continue
        keep.append(i)
    return keep


def _minmax(x: np.ndarray) -> np.ndarray:
    lo, hi = float(x.min()), float(x.max())
    return np.zeros_like(x) if hi - lo < 1e-12 else (x - lo) / (hi - lo)


def select_top(scores, on_graph, k: int, off_graph_slots: int) -> list[int]:
    """Indices of the top k (input is already sorted by score), guaranteeing at least
    off_graph_slots documents that are not anchored in this pipeline's lineage graph."""
    top = list(range(min(k, len(scores))))
    off = [i for i in top if not on_graph[i]]
    need = min(off_graph_slots, k) - len(off)
    if need > 0:
        extra = [i for i in range(k, len(scores)) if not on_graph[i]][:need]
        on = [i for i in top if on_graph[i]]
        top = sorted(on[: k - len(off) - len(extra)] + off + extra)
    return top


@dataclass
class Weights:
    dense: float = 1.0
    bm25: float = 0.0
    lineage: float = 0.0
    temporal: float = 0.0


def load_weights(config: str) -> Weights:
    """Weights tuned on the dev split (retrieval/weights.json)."""
    data = json.loads(WEIGHTS_PATH.read_text())
    return Weights(**data[config]["weights"])


@dataclass
class Ranked:
    doc: dict
    score: float
    parts: dict = field(default_factory=dict)


class Retriever:
    _indexes: dict = {}

    def __init__(self, mode: str, weights: Weights | None = None, env=None, exclude_case: str | None = None,
                 off_graph_slots: int = 2, docs=None):
        if mode not in ("dense", "bm25", "hybrid", "rerank"):
            raise ValueError(mode)
        if mode == "rerank" and env is None:
            raise ValueError("rerank needs the case env for lineage and temporal signals")
        self.mode, self.env, self.off_graph_slots = mode, env, off_graph_slots
        self.weights = weights or {"dense": Weights(1, 0, 0, 0), "bm25": Weights(0, 1, 0, 0)}.get(mode) or Weights()
        all_docs = tuple(docs) if docs is not None else load_docs()
        key = id(all_docs) if docs is not None else "default"
        if key not in Retriever._indexes:
            Retriever._indexes[key] = (all_docs, DenseIndex(all_docs), BM25Index(all_docs))
        self.all_docs, self.dense, self.bm25 = Retriever._indexes[key]
        self.keep = np.array([(d.get("meta") or {}).get("source_case") != exclude_case or exclude_case is None
                              for d in self.all_docs])
        self.signals = CaseSignals(env) if env is not None else None
        self.name = f"{mode}"

    def rank(self, query: str) -> list[Ranked]:
        idx = np.flatnonzero(self.keep)
        docs = [self.all_docs[i] for i in idx]
        w = self.weights
        dense = _minmax(self.dense.scores(query)[idx])
        bm25 = _minmax(self.bm25.scores(query)[idx])
        lin = np.zeros(len(docs))
        tmp = np.zeros(len(docs))
        if self.mode == "rerank":
            lin = np.array([self.signals.lineage_proximity(d) for d in docs])
            tmp = np.array([self.signals.temporal_overlap(d) for d in docs])
        if self.mode == "dense":
            score = dense
        elif self.mode == "bm25":
            score = bm25
        else:
            score = w.dense * dense + w.bm25 * bm25 + w.lineage * lin + w.temporal * tmp
        order = sorted(range(len(docs)), key=lambda i: (-score[i], docs[i]["doc_id"]))
        return [Ranked(docs[i], float(score[i]), {"dense": float(dense[i]), "bm25": float(bm25[i]),
                                                   "lineage": float(lin[i]), "temporal": float(tmp[i])}) for i in order]

    def top(self, query: str, k: int) -> list[Ranked]:
        ranked = self.rank(query)
        ranked = [ranked[i] for i in cap_incidents([r.doc["kind"] for r in ranked])]
        if self.mode != "rerank":
            return ranked[:k]
        keep = select_top([r.score for r in ranked], [self.signals.on_graph(r.doc) for r in ranked], k, self.off_graph_slots)
        return [ranked[i] for i in keep]

    def search(self, query: str, k: int) -> list[dict]:
        """Interface used by the retrieve_runbook_or_incident tool."""
        return [{"doc_id": r.doc["doc_id"], "title": r.doc["title"], "text": r.doc["text"], "score": r.score}
                for r in self.top(query, k)]
