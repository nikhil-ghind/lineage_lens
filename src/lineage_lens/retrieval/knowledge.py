"""Load the global knowledge corpus (runbooks + case cards) into Chunks (A11, doc §12)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from lineage_lens.schemas import Chunk, IncidentSpec, Split

# Pipelines whose incidents are dev split (A8). Used when an incident.yaml can't be found.
DEV_PIPELINES: frozenset[str] = frozenset({"shop", "toy"})


def parse_front_matter(text: str) -> tuple[dict[str, Any], str]:
    """Split a ``---``-delimited YAML front matter block from the Markdown body."""
    if not text.startswith("---"):
        raise ValueError("missing YAML front matter")
    _, meta, body = text.split("---", 2)
    data = yaml.safe_load(meta) or {}
    if not isinstance(data, dict):
        raise ValueError("front matter is not a mapping")
    return data, body.strip()


def card_split(
    meta: dict[str, Any], incidents_root: Path | None = None,
    dev_pipelines: frozenset[str] = DEV_PIPELINES,
) -> Split | None:
    """Split of the incident a case card was made from; None if unknown."""
    iid = meta.get("incident_id")
    if incidents_root is not None and iid:
        spec_path = Path(incidents_root) / str(iid) / "incident.yaml"
        if spec_path.exists():
            return IncidentSpec.model_validate(yaml.safe_load(spec_path.read_text())).split
    pipeline = meta.get("pipeline") or (str(iid).split("-")[0] if iid else None)
    if pipeline is None:
        return None
    return "dev" if pipeline in dev_pipelines else "test"


def load_knowledge(
    knowledge_dir: Path, split_filter: Split | None = "dev", *,
    incidents_root: Path | None = None, dev_pipelines: frozenset[str] = DEV_PIPELINES,
) -> list[Chunk]:
    """Runbooks + case cards as Chunks.

    ``split_filter="dev"`` (the default, and the only value allowed for indexing) keeps
    only case cards whose incident is dev split; cards of unknown split are dropped.
    ``split_filter=None`` loads every card and is meant only for audits such as
    ``scripts/check_leakage.py``. The split comes from ``incidents_root/<id>/incident.yaml``
    when available, else from the card's pipeline (``dev_pipelines``).
    """
    if split_filter == "test":
        raise ValueError("test-split case cards must never be indexed")
    root = Path(knowledge_dir)
    chunks: list[Chunk] = []
    for f in sorted((root / "runbooks").glob("*.md")):
        meta, body = parse_front_matter(f.read_text())
        title = meta.get("title", "")
        chunks.append(Chunk(
            chunk_id=str(meta.get("id") or f"rb-{f.stem}"),
            text=f"Runbook: {title}\n{body}" if title else f"Runbook:\n{body}",
            source="runbook", nodes=[], timestamp=None,
        ))
    for f in sorted((root / "case_cards").glob("*.md")):
        meta, body = parse_front_matter(f.read_text())
        if split_filter is not None and card_split(meta, incidents_root, dev_pipelines) != split_filter:
            continue
        root_node = meta.get("root_cause_component")
        chunks.append(Chunk(
            chunk_id=str(meta.get("id") or f"cc-{f.stem}"),
            text=f"Past incident ({meta.get('fault_type', 'unknown')}): {body}",
            source="case_card", nodes=[root_node] if root_node else [], timestamp=None,
        ))
    return chunks
