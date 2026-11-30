"""Dense / hybrid / lineage-reranked retrieval (BUILD_PLAN.md §5.5).

Pipeline per query:
1. score every chunk on dense cosine and BM25, min-max normalize each over the corpus;
2. keep the top ``N_CANDIDATES`` by the text score ``w_dense*dense + w_bm25*bm25``
   (plain ``dense+bm25`` if both weights are 0);
3. over those candidates, min-max normalize dense, bm25, lineage and incident_day and
   compute ``final = w_d*dense + w_b*bm25 + w_l*lineage + w_i*incident_day``;
4. ``hybrid_lineage`` returns ``k*(1-r)`` on-graph plus ``k*r`` off-graph hits
   (r = ``off_graph_share``); ``dense`` / ``hybrid`` return the plain top k.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Literal

import numpy as np

from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.retrieval.encoders import Encoder, tokenize
from lineage_lens.schemas import Chunk, Hit

Mode = Literal["dense", "hybrid", "hybrid_lineage"]
N_CANDIDATES = 50
DEFAULT_WEIGHTS = {"w_dense": 0.35, "w_bm25": 0.35, "w_lineage": 0.2, "w_incident_day": 0.1}
_WEIGHT_KEYS = tuple(DEFAULT_WEIGHTS)
# Signals each mode may use; the other weights are forced to 0.
_MODE_KEYS: dict[str, tuple[str, ...]] = {
    "dense": ("w_dense",),
    "hybrid": ("w_dense", "w_bm25"),
    "hybrid_lineage": _WEIGHT_KEYS,
}


def minmax(x: np.ndarray) -> np.ndarray:
    """Min-max normalize to [0, 1]; a constant signal becomes all zeros."""
    x = np.asarray(x, dtype=np.float64)
    if x.size == 0:
        return x
    lo, hi = float(x.min()), float(x.max())
    if hi - lo < 1e-12:
        return np.zeros_like(x)
    return (x - lo) / (hi - lo)


def mode_weights(mode: Mode, weights: dict[str, float] | None = None) -> dict[str, float]:
    if mode not in _MODE_KEYS:
        raise ValueError(f"unknown retrieval mode: {mode}")
    w = dict(DEFAULT_WEIGHTS)
    if weights:
        unknown = set(weights) - set(_WEIGHT_KEYS) - {"off_graph_share", "k"}
        if unknown:
            raise ValueError(f"unknown weight keys: {sorted(unknown)}")
        w.update({key: float(v) for key, v in weights.items() if key in _WEIGHT_KEYS})
    return {key: (w[key] if key in _MODE_KEYS[mode] else 0.0) for key in _WEIGHT_KEYS}


class HybridRetriever:
    """Implements ``schemas.Retriever`` over an in-memory list of chunks."""

    def __init__(
        self, chunks: list[Chunk], graph: LineageGraph | None, encoder: Encoder, *,
        mode: Mode = "hybrid_lineage", weights: dict[str, float] | None = None,
        off_graph_share: float = 0.2,
    ):
        if not 0.0 <= off_graph_share <= 1.0:
            raise ValueError("off_graph_share must be in [0, 1]")
        self.chunks = list(chunks)
        self.graph = graph
        self.encoder = encoder
        self.mode = mode
        self.weights = mode_weights(mode, weights)
        self.off_graph_share = off_graph_share
        texts = [c.text for c in self.chunks]
        self._emb = encoder.encode(texts) if texts else np.zeros((0, 1), dtype=np.float32)
        self._bm25 = None
        if texts:
            from rank_bm25 import BM25Okapi  # lazy: optional 'retrieval' extra

            self._bm25 = BM25Okapi([tokenize(t) or ["_empty_"] for t in texts])

    # ------------------------------------------------------------------ signals
    def _lineage(self, chunk: Chunk, failing_node: str | None) -> tuple[float, bool]:
        """(1/(1+min distance), on_graph). Global docs get 0.5 and are off-graph."""
        if not chunk.nodes:
            return 0.5, False
        if failing_node is None or self.graph is None:
            return 0.0, False
        dists = [d for n in chunk.nodes if (d := self.graph.distance(n, failing_node)) is not None]
        if not dists:
            return 0.0, False
        return 1.0 / (1.0 + min(dists)), True

    @staticmethod
    def _incident_day(chunk: Chunk, incident_date: str | None) -> float:
        if chunk.timestamp is None:
            return 0.5
        if incident_date is None:
            return 0.0
        # Incident window (contract v1.2): from the end of the previous day's run
        # (06:30Z) onward. Change-log entries between the runs count as incident-day.
        start = datetime.combine(
            date.fromisoformat(incident_date[:10]) - timedelta(days=1), time(6, 30),
            tzinfo=UTC)
        ts = chunk.timestamp if chunk.timestamp.tzinfo else chunk.timestamp.replace(
            tzinfo=UTC)
        return 1.0 if ts >= start else 0.0

    # ------------------------------------------------------------------ search
    def search(
        self, query: str, k: int, *, failing_node: str | None = None,
        incident_date: str | None = None,
    ) -> list[Hit]:
        if k <= 0 or not self.chunks:
            return []
        w = self.weights
        q = self.encoder.encode([query])[0]
        dense_all = self._emb @ q
        bm25_all = np.asarray(self._bm25.get_scores(tokenize(query)), dtype=np.float64)

        # first stage: top-N by the text signals
        dn, bn = minmax(dense_all), minmax(bm25_all)
        if w["w_dense"] + w["w_bm25"] > 0:
            text = w["w_dense"] * dn + w["w_bm25"] * bn
        else:
            text = dn + bn
        cand = sorted(range(len(self.chunks)), key=lambda i: (-text[i], i))[:N_CANDIDATES]

        # rerank candidates
        lin_on = [self._lineage(self.chunks[i], failing_node) for i in cand]
        signals = {
            "dense": minmax(dense_all[cand]),
            "bm25": minmax(bm25_all[cand]),
            "lineage": minmax(np.array([v for v, _ in lin_on])),
            "incident_day": minmax(np.array(
                [self._incident_day(self.chunks[i], incident_date) for i in cand])),
        }
        final = (w["w_dense"] * signals["dense"] + w["w_bm25"] * signals["bm25"]
                 + w["w_lineage"] * signals["lineage"]
                 + w["w_incident_day"] * signals["incident_day"])
        hits = [
            Hit(
                chunk=self.chunks[i],
                scores={**{name: float(s[j]) for name, s in signals.items()},
                        "final": float(final[j])},
                on_graph=lin_on[j][1],
            )
            for j, i in enumerate(cand)
        ]
        order = sorted(range(len(hits)), key=lambda j: (-final[j], cand[j]))
        ranked = [hits[j] for j in order]
        if self.mode != "hybrid_lineage":
            return ranked[:k]
        return self._apply_share(ranked, k)

    def _apply_share(self, ranked: list[Hit], k: int) -> list[Hit]:
        """Keep k*(1-r) on-graph and k*r off-graph hits, filling from the other pool."""
        n_off = int(round(k * self.off_graph_share))
        on = [h for h in ranked if h.on_graph]
        off = [h for h in ranked if not h.on_graph]
        take_off = min(n_off, len(off))
        take_on = min(k - take_off, len(on))
        take_off = min(k - take_on, len(off))
        chosen = {id(h) for h in on[:take_on] + off[:take_off]}
        return [h for h in ranked if id(h) in chosen]
