"""Append-only evidence ledger (JSONL).

Every tool call becomes one entry with a stable evidence id (ev-0001, ...),
its arguments, latency, and a SHA-256 of the canonical result, so any cited
evidence can be re-run later and checked. Entries are hash-chained: each one
stores the previous entry's hash, so editing or deleting a line is detectable.
There is deliberately no update or delete method.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def sha256(obj) -> str:
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


GENESIS = "0" * 64


class LedgerCorrupt(Exception):
    pass


class Ledger:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._entries: list[dict] = []
        if self.path.exists():
            self._entries = [json.loads(l) for l in self.path.read_text().splitlines() if l.strip()]
            if not self.verify():
                raise LedgerCorrupt(self.path)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.touch()

    def append(self, record: dict) -> dict:
        seq = len(self._entries) + 1
        entry = {
            **copy.deepcopy(record),
            "seq": seq,
            "evidence_id": f"ev-{seq:04d}",
            "prev_hash": self._entries[-1]["entry_hash"] if self._entries else GENESIS,
        }
        entry["entry_hash"] = sha256({k: v for k, v in entry.items() if k != "entry_hash"})
        with self.path.open("a") as f:
            f.write(canonical(entry) + "\n")
        self._entries.append(entry)
        return copy.deepcopy(entry)

    def entries(self) -> list[dict]:
        return copy.deepcopy(self._entries)

    def get(self, evidence_id: str) -> dict:
        for e in self._entries:
            if e["evidence_id"] == evidence_id:
                return copy.deepcopy(e)
        raise KeyError(evidence_id)

    def __len__(self) -> int:
        return len(self._entries)

    def verify(self) -> bool:
        """Re-read the file and check the hash chain end to end."""
        prev = GENESIS
        lines = [l for l in self.path.read_text().splitlines() if l.strip()]
        for i, line in enumerate(lines, 1):
            e = json.loads(line)
            if e.get("seq") != i or e.get("prev_hash") != prev:
                return False
            if e.get("entry_hash") != sha256({k: v for k, v in e.items() if k != "entry_hash"}):
                return False
            if e.get("result") is not None and e.get("result_hash") != sha256(e["result"]):
                return False
            prev = e["entry_hash"]
        return True
