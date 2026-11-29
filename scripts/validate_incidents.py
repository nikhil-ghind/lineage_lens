"""Validate every incident by execution (BUILD_PLAN.md §3.4, workspace_format.md §10).

For each `incidents/<id>/incident.yaml`, load gold.yaml and the workspace
`workspaces/<id>/`, then run `validate_incident`. Prints failures; exits 1 if any fail.

Usage:
    python scripts/validate_incidents.py [--incidents incidents] [--workspaces workspaces]
        [--only <id> ...] [--jobs N]
"""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
PIPELINE_DIRS = {
    "toy": REPO / "tests" / "fixtures" / "toy_pipeline",
    "shop": REPO / "pipelines" / "shop",
    "rides": REPO / "pipelines" / "rides",
    "saas": REPO / "pipelines" / "saas",
}


def validate_one(incident_dir: str, workspaces: str) -> dict[str, Any]:
    import yaml

    from lineage_lens.schemas import Gold, IncidentSpec, Workspace
    from lineage_lens.sim.validate import validate_incident

    t0 = time.time()
    d = Path(incident_dir)
    iid = d.name
    try:
        spec = IncidentSpec.model_validate(yaml.safe_load((d / "incident.yaml").read_text()))
        iid = spec.incident_id
        gold_path = d / "gold.yaml"
        gold = (Gold.model_validate(yaml.safe_load(gold_path.read_text()))
                if gold_path.exists() else None)
        ws = Workspace(Path(workspaces).resolve() / spec.incident_id)
        if not ws.root.exists():
            return {"incident_id": iid, "passed": False, "seconds": 0.0,
                    "messages": [f"workspace {ws.root} does not exist"]}
        rep = validate_incident(spec, ws, gold, PIPELINE_DIRS.get(spec.pipeline))
        return {"incident_id": iid, "passed": rep.passed, "messages": rep.messages,
                "seconds": round(time.time() - t0, 1),
                "checks": {"broken_alert_ok": rep.broken_alert_ok, "fixed_ok": rep.fixed_ok,
                           "causal_path_ok": rep.causal_path_ok}}
    except Exception as e:
        return {"incident_id": iid, "passed": False, "seconds": round(time.time() - t0, 1),
                "messages": [f"{type(e).__name__}: {e}"]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--incidents", type=Path, default=REPO / "incidents")
    ap.add_argument("--workspaces", type=Path, default=REPO / "workspaces")
    ap.add_argument("--only", nargs="+", default=None, help="validate only these ids")
    ap.add_argument("--jobs", type=int, default=1)
    args = ap.parse_args(argv)

    dirs = sorted(p.parent for p in args.incidents.glob("*/incident.yaml"))
    if args.only:
        dirs = [d for d in dirs if d.name in set(args.only)]
    if not dirs:
        print(f"no incidents under {args.incidents}")
        return 1

    t0 = time.time()
    items = [(str(d), str(args.workspaces)) for d in dirs]
    if args.jobs <= 1:
        results = [validate_one(*it) for it in items]
    else:
        with ProcessPoolExecutor(max_workers=args.jobs) as ex:
            results = list(ex.map(validate_one, *zip(*items, strict=True)))

    failed = [r for r in results if not r["passed"]]
    for r in results:
        print(f"{'PASS' if r['passed'] else 'FAIL'} {r['incident_id']} ({r['seconds']}s)")
    for r in failed:
        print(f"\n{r['incident_id']}: {r.get('checks', {})}")
        for m in r["messages"]:
            print(f"  - {m}")
    print(f"\n{len(results) - len(failed)}/{len(results)} passed "
          f"in {time.time() - t0:.0f}s")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
