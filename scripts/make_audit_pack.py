"""Build the blinded human-audit pack (BUILD_PLAN.md §8, Wave 6 "audit-pack").

    python scripts/make_audit_pack.py [--n 20] [--seed 258]
    python scripts/make_audit_pack.py --score audit/answer_sheet.csv

Build mode picks about `--n` test-split incidents (no `-inj` copies), stratified across
fault classes: one per class first, then a second per class until `--n`, with a seeded
shuffle inside each class. For each pick it copies **only** `observable/` to
`audit/pack/<blind_id>/` (blind ids `A01`, `A02`, ... in shuffled order) and replaces
every occurrence of the incident id in text files with the blind id, so run ids become
`<blind_id>-day{N}`. It then checks that no file name or file content (including the
DuckDB file's bytes) contains the incident id or any fault-class name, and fails if one
does. It writes `audit/key.csv` (blind_id -> incident_id, gitignored) and a blank
`audit/answer_sheet.csv`.

Score mode compares a filled sheet with gold and prints joint accuracy
(root_cause_component and fault_type both correct; blank rows count as wrong).
"""

from __future__ import annotations

import argparse
import csv
import random
import shutil
import sys
from collections import defaultdict
from pathlib import Path

import yaml

from lineage_lens.schemas import FAULT_TYPES, Gold, IncidentSpec

REPO = Path(__file__).resolve().parent.parent
SHEET_FIELDS = ["blind_id", "root_cause_component", "fault_type", "confidence", "notes"]
TEXT_SUFFIXES = {".json", ".jsonl", ".log", ".sql", ".yml", ".yaml", ".txt", ".md", ".csv"}


def load_specs(incidents: Path) -> list[IncidentSpec]:
    specs = []
    for p in sorted(incidents.glob("*/incident.yaml")):
        spec = IncidentSpec.model_validate(yaml.safe_load(p.read_text()))
        if spec.split == "test" and not spec.injection_text:
            specs.append(spec)
    return specs


def select_incidents(specs: list[IncidentSpec], n: int, seed: int) -> list[str]:
    """Round-robin over fault classes (seeded order inside each class) until n picks."""
    rng = random.Random(seed)
    by_class: dict[str, list[str]] = defaultdict(list)
    for s in specs:
        by_class[s.fault_type].append(s.incident_id)
    classes = sorted(by_class)
    for c in classes:
        by_class[c].sort()
        rng.shuffle(by_class[c])
    picked: list[str] = []
    rnd = 0
    while len(picked) < n and any(len(v) > rnd for v in by_class.values()):
        order = classes[:]
        rng.shuffle(order)
        for c in order:
            if len(picked) == n:
                break
            if len(by_class[c]) > rnd:
                picked.append(by_class[c][rnd])
        rnd += 1
    rng.shuffle(picked)
    return picked


def forbidden_strings(incident_id: str) -> list[str]:
    return [incident_id, *FAULT_TYPES]


def find_leaks(root: Path, forbidden: list[str]) -> list[str]:
    """Every path or file content under root that contains a forbidden string."""
    leaks = []
    needles = [(s, s.encode()) for s in forbidden]
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root.parent).as_posix()
        leaks += [f"path {rel}: {s}" for s, _ in needles if s in rel]
        if p.is_file():
            data = p.read_bytes()
            leaks += [f"file {rel}: {s}" for s, b in needles if b in data]
    return leaks


def blind_copy(observable: Path, dest: Path, incident_id: str, blind_id: str) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(observable, dest)
    for p in dest.rglob("*"):
        if p.is_file() and p.suffix in TEXT_SUFFIXES:
            text = p.read_text()
            if incident_id in text:
                p.write_text(text.replace(incident_id, blind_id))
    leaks = find_leaks(dest, forbidden_strings(incident_id))
    if leaks:
        raise SystemExit(f"{blind_id} ({incident_id}) leaks:\n  " + "\n  ".join(leaks))


def build_pack(incidents: Path, workspaces: Path, out: Path, n: int, seed: int) -> list[tuple[str, str]]:
    picked = select_incidents(load_specs(incidents), n, seed)
    pack = out / "pack"
    if pack.exists():
        shutil.rmtree(pack)
    pack.mkdir(parents=True)
    rows = []
    for i, incident_id in enumerate(picked, start=1):
        blind_id = f"A{i:02d}"
        observable = workspaces / incident_id / "observable"
        if not observable.is_dir():
            raise SystemExit(f"missing {observable}; build workspaces first")
        blind_copy(observable, pack / blind_id, incident_id, blind_id)
        rows.append((blind_id, incident_id))
    with (out / "key.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["blind_id", "incident_id"])
        w.writerows(rows)
    with (out / "answer_sheet.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(SHEET_FIELDS)
        w.writerows([[b, "", "", "", ""] for b, _ in rows])
    return rows


def score_sheet(sheet: Path, key: Path, incidents: Path) -> dict[str, float]:
    """Joint, component and fault accuracy of a filled answer sheet against gold."""
    key_map = {r["blind_id"]: r["incident_id"] for r in csv.DictReader(key.open())}
    answers = {r["blind_id"]: r for r in csv.DictReader(sheet.open())}
    n = len(key_map)
    comp = fault = joint = 0
    for blind_id, incident_id in key_map.items():
        gold = Gold.model_validate(yaml.safe_load((incidents / incident_id / "gold.yaml").read_text()))
        a = answers.get(blind_id, {})
        c_ok = (a.get("root_cause_component") or "").strip() == gold.root_cause_component
        f_ok = (a.get("fault_type") or "").strip() == gold.fault_type
        comp += c_ok
        fault += f_ok
        joint += c_ok and f_ok
    return {"n": n, "joint_accuracy": joint / n if n else 0.0,
            "component_accuracy": comp / n if n else 0.0,
            "fault_accuracy": fault / n if n else 0.0}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--incidents", type=Path, default=REPO / "incidents")
    ap.add_argument("--workspaces", type=Path, default=REPO / "workspaces")
    ap.add_argument("--out", type=Path, default=REPO / "audit", help="audit dir")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed", type=int, default=258)
    ap.add_argument("--score", type=Path, default=None, help="filled answer sheet to score")
    ap.add_argument("--key", type=Path, default=None, help="key.csv (default <out>/key.csv)")
    args = ap.parse_args(argv)

    if args.score:
        res = score_sheet(args.score, args.key or args.out / "key.csv", args.incidents)
        print(f"n={res['n']}  joint={res['joint_accuracy']:.3f}  "
              f"component={res['component_accuracy']:.3f}  fault={res['fault_accuracy']:.3f}")
        return 0
    rows = build_pack(args.incidents, args.workspaces, args.out, args.n, args.seed)
    print(f"wrote {len(rows)} blinded incidents to {args.out / 'pack'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
