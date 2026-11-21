"""Lexical retrieval: BM25 over title + text."""

from __future__ import annotations

import numpy as np
from rank_bm25 import BM25Okapi

from retrieval.corpus import tokenize


class BM25Index:
    def __init__(self, docs):
        self.docs = list(docs)
        self.bm25 = BM25Okapi([tokenize(d["title"] + "\n" + d["text"]) for d in self.docs])

    def scores(self, query: str) -> np.ndarray:
        return np.asarray(self.bm25.get_scores(tokenize(query)), dtype=float)
