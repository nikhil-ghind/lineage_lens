"""Leakage guard (BUILD_PLAN.md §3.5).

Fails if any test-split incident's gold strings (root node id, ``reference_fix``
description) appear in a global chunk (runbook or case card), or if a case card made
from a test-split incident is in the corpus. Incident-local chunks are not checked:
they legitimately mention the incident's own nodes.

Usage: python scripts/check_leakage.py [--knowledge knowledge] [--incidents incidents]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

from lineage_lens.retrieval.knowledge import load_knowledge
from lineage_lens.schemas import Chunk, Gold, IncidentSpec

GLOBAL_SOURCES = ("runbook", "case_card")


def _incidents(incidents_root: Path, split: str) -> list[tuple[str, Gold]]:
    out = []
    for spec_path in sorted(Path(incidents_root).glob("*/incident.yaml")):
        spec = IncidentSpec.model_validate(yaml.safe_load(spec_path.read_text()))
        gold_path = spec_path.parent / "gold.yaml"
        if spec.split != split or not gold_path.exists():
            continue
        out.append((spec.incident_id, Gold.model_validate(yaml.safe_load(gold_path.read_text()))))
    return out


def _test_incidents(incidents_root: Path) -> list[tuple[str, Gold]]:
    return _incidents(incidents_root, "test")


def gold_strings(gold: Gold) -> list[str]:
    strings = [gold.root_cause_component]
    desc = gold.reference_fix.get("description")
    if isinstance(desc, str) and desc.strip():
        strings.append(desc.strip())
    return strings


def check_leakage(global_chunks: list[Chunk], incidents_root: Path) -> list[str]:
    """Return a list of problems (empty = clean)."""
    problems: list[str] = []
    chunks = [c for c in global_chunks if c.source in GLOBAL_SOURCES]
    # Strings that also occur in some dev incident's gold are generic fault-class text
    # (e.g. a templated fix sentence), not test-specific information.
    dev_strings = {x.lower() for _, g in _incidents(incidents_root, "dev") for x in gold_strings(g)}
    for iid, gold in _test_incidents(incidents_root):
        for c in chunks:
            if c.source == "case_card" and (c.chunk_id == f"cc-{iid}" or iid in c.text):
                problems.append(f"{c.chunk_id}: case card from test incident {iid} is indexed")
            text = c.text.lower()
            for s in gold_strings(gold):
                if s.lower() in dev_strings:
                    continue
                if s.lower() in text or s in c.nodes:
                    problems.append(f"{c.chunk_id}: contains gold string {s!r} of test incident {iid}")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--knowledge", type=Path, default=Path("knowledge"))
    ap.add_argument("--incidents", type=Path, default=Path("incidents"))
    ap.add_argument("--indexed-only", action="store_true",
                    help="check only what load_knowledge(split_filter='dev') would index "
                         "(default: audit every file in the knowledge dir)")
    args = ap.parse_args(argv)
    split = "dev" if args.indexed_only else None
    chunks = load_knowledge(args.knowledge, split_filter=split, incidents_root=args.incidents)
    problems = check_leakage(chunks, args.incidents)
    for p in problems:
        print("LEAK:", p)
    print(f"checked {len(chunks)} global chunks: {'FAIL' if problems else 'OK'}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
