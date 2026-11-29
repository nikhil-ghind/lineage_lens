"""Text encoders for dense retrieval (A22). Every encoder returns L2-normalized rows."""

from __future__ import annotations

import hashlib
import re
from typing import Protocol, runtime_checkable

import numpy as np

_WORD = re.compile(r"[a-z0-9_.]+")
_PART = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    """Lowercased tokens: whole identifiers (``model.toy.fct_orders``) plus their parts.

    Shared by the hashing encoder and BM25, so ids like ``fct_orders`` match both as a
    whole and as ``fct`` / ``orders``.
    """
    out: list[str] = []
    for word in _WORD.findall(text.lower()):
        word = word.strip("._")
        if not word:
            continue
        parts = _PART.findall(word)
        if len(parts) > 1:
            out.append(word)
        out.extend(parts)
    return out


def l2_normalize(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


@runtime_checkable
class Encoder(Protocol):
    def encode(self, texts: list[str]) -> np.ndarray:
        """Return a float32 array of shape (len(texts), dim) with L2-normalized rows."""
        ...


class HashingEncoder:
    """Deterministic hashed bag of words. Used in tests and as a fallback encoder."""

    def __init__(self, dim: int = 1024):
        self.dim = dim

    def _bucket(self, token: str) -> tuple[int, float]:
        h = int.from_bytes(hashlib.md5(token.encode()).digest()[:8], "little")
        return h % self.dim, (1.0 if (h >> 63) & 1 == 0 else -1.0)

    def encode(self, texts: list[str]) -> np.ndarray:
        m = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, text in enumerate(texts):
            for tok in tokenize(text):
                j, sign = self._bucket(tok)
                m[i, j] += sign
        return l2_normalize(m)


class MiniLMEncoder:
    """``sentence-transformers/all-MiniLM-L6-v2``, loaded lazily on first use."""

    MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"

    def __init__(self, model_name: str = MODEL_NAME, batch_size: int = 64):
        self.model_name = model_name
        self.batch_size = batch_size
        self._model = None

    def encode(self, texts: list[str]) -> np.ndarray:
        if self._model is None:
            from sentence_transformers import SentenceTransformer  # lazy: heavy import

            self._model = SentenceTransformer(self.model_name)
        emb = self._model.encode(
            list(texts), batch_size=self.batch_size, convert_to_numpy=True,
            normalize_embeddings=True, show_progress_bar=False,
        )
        return l2_normalize(np.asarray(emb, dtype=np.float32))
