"""Dense retrieval: BAAI/bge-small-en-v1.5 embeddings, cosine similarity (numpy).

Document embeddings are cached on disk by corpus hash, so they are computed once.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np

from retrieval.corpus import corpus_hash

MODEL_NAME = "BAAI/bge-small-en-v1.5"
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "  # bge retrieval instruction
CACHE_DIR = Path(__file__).resolve().parent.parent / "runs" / "emb_cache"


@lru_cache(maxsize=1)
def _model():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(MODEL_NAME, device="cpu")


def embed(texts: list[str]) -> np.ndarray:
    return np.asarray(_model().encode(texts, normalize_embeddings=True, batch_size=32, show_progress_bar=False))


class DenseIndex:
    def __init__(self, docs):
        self.docs = list(docs)
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = CACHE_DIR / f"{MODEL_NAME.replace('/', '_')}_{corpus_hash(self.docs)}.npy"
        if path.exists():
            self.matrix = np.load(path)
        else:
            self.matrix = embed([d["title"] + "\n" + d["text"] for d in self.docs])
            np.save(path, self.matrix)

    def scores(self, query: str) -> np.ndarray:
        q = embed([QUERY_PREFIX + query])[0]
        return self.matrix @ q
