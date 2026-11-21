"""Load the retrieval corpus (retrieval/corpus/docs.jsonl). The only data retrieval reads."""

from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

CORPUS_PATH = Path(__file__).resolve().parent / "corpus" / "docs.jsonl"


@lru_cache(maxsize=4)
def load_docs(path: Path = CORPUS_PATH) -> tuple[dict, ...]:
    return tuple(json.loads(l) for l in Path(path).read_text().splitlines() if l.strip())


def corpus_hash(docs) -> str:
    return hashlib.sha256("".join(d["doc_id"] + d["title"] + d["text"] for d in docs).encode()).hexdigest()[:16]


_TOKEN = re.compile(r"[a-z0-9_]+(?:\.[a-z0-9_]+)*")


def tokenize(text: str) -> list[str]:
    """Lowercase tokens. Compound identifiers (raw.payments, stg_payments) are kept whole AND split
    into parts, so exact identifiers match exactly and their parts still match prose."""
    out = []
    for tok in _TOKEN.findall(text.lower()):
        out.append(tok)
        parts = [p for p in re.split(r"[._]", tok) if p]
        if len(parts) > 1:
            out.extend(parts)
    return out
