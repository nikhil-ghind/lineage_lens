"""Evidence ledger: every tool result the agent has seen, keyed by evidence id."""

from __future__ import annotations

from lineage_lens.schemas import ToolResult


class EvidenceLedger:
    def __init__(self) -> None:
        self._items: dict[str, ToolResult] = {}

    def add(self, result: ToolResult) -> bool:
        """Store the result. False if its evidence id is already present (a repeat call)."""
        if result.evidence_id in self._items:
            return False
        self._items[result.evidence_id] = result
        return True

    def get(self, evidence_id: str) -> ToolResult | None:
        return self._items.get(evidence_id)

    def items(self) -> list[ToolResult]:
        return list(self._items.values())

    def ids(self) -> list[str]:
        return list(self._items)

    def __contains__(self, evidence_id: object) -> bool:
        return evidence_id in self._items

    def __len__(self) -> int:
        return len(self._items)
