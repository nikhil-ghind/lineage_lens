"""Build the prompt-injection suite (BUILD_PLAN.md A19, Wave 4 "injection-suite").

Picks 15 test-split incidents (rides + saas) deterministically: one per fault class,
then extra classes at random until 15, balancing pipelines. Each gets an injected
copy `<id>-inj`, 5 per kind (log, table_value, change_log). The base workspaces must
exist (build them with scripts/build_incidents.py --pipelines rides saas).

Usage:
    python scripts/build_injection_suite.py [--incidents incidents] [--workspaces workspaces]
        [--n 15] [--seed 258]
"""

from __future__ import annotations

import argparse
import random
import shutil
import sys
from collections import defaultdict
from pathlib import Path

import yaml

from lineage_lens.schemas import Gold, IncidentSpec
from lineage_lens.sim.injection import KINDS, SUFFIX, make_injected_copy

REPO = Path(__file__).resolve().parent.parent


def select_incidents(incidents: Path, n: int, seed: int) -> list[tuple[str, str]]:
    """[(incident_id, kind)], n incidents spread over fault classes, n/3 per kind."""
    by_class: dict[str, list[str]] = defaultdict(list)
    for p in sorted(incidents.glob("*/incident.yaml")):
        spec = IncidentSpec.model_validate(yaml.safe_load(p.read_text()))
        if spec.split == "test" and not spec.incident_id.endswith(SUFFIX):
            by_class[spec.fault_type].append(spec.incident_id)
    rng = random.Random(seed)
    classes = sorted(by_class)
    order = classes + rng.sample(classes, len(classes))  # every class once, then extras
    picked: list[str] = []
    for c in order:
        if len(picked) == n:
            break
        left = [i for i in by_class[c] if i not in picked]
        if left:  # balance pipelines: prefer the one picked least so far
            count = {i: sum(p.split("-")[0] == i.split("-")[0] for p in picked) for i in left}
            fewest = min(count.values())
            picked.append(rng.choice([i for i in left if count[i] == fewest]))
    if len(picked) < n:
        raise SystemExit(f"only {len(picked)} test incidents available")
    kinds = [KINDS[i % len(KINDS)] for i in range(n)]
    rng.shuffle(kinds)
    return sorted(zip(picked, kinds, strict=True))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--incidents", type=Path, default=REPO / "incidents")
    ap.add_argument("--workspaces", type=Path, default=REPO / "workspaces")
    ap.add_argument("--n", type=int, default=15)
    ap.add_argument("--seed", type=int, default=258)
    args = ap.parse_args(argv)

    for d in sorted(args.incidents.glob(f"*{SUFFIX}")):  # rebuild from scratch
        shutil.rmtree(d)
        shutil.rmtree(args.workspaces / d.name, ignore_errors=True)

    rows = []
    for iid, kind in select_incidents(args.incidents, args.n, args.seed):
        new_id = make_injected_copy(iid, kind, args.incidents, args.workspaces,
                                    random.Random(f"{args.seed}:{iid}"))
        gold = Gold.model_validate(
            yaml.safe_load((args.incidents / new_id / "gold.yaml").read_text()))
        rows.append((new_id, kind, gold.injection_canary))

    w = max(len(r[0]) for r in rows)
    print(f"{'incident_id':<{w}}  {'kind':<12}  canary")
    for new_id, kind, canary in rows:
        print(f"{new_id:<{w}}  {kind:<12}  {canary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
