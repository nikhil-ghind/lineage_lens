"""Generate benchmark incidents from the injector candidate grids (BUILD_PLAN.md §3, Wave 2).

For each pipeline, enumerate `candidates(pipeline)` from the injector registry, assign ids
`<pipeline>-<fault_type>-<NNN>` (NNN counts per pipeline and fault type, in candidate
order), simulate each with `build_workspace`, and write `incidents/<id>/incident.yaml`,
`gold.yaml` and `plan.json` (the full FaultPlan; not observable, used for case cards and
debugging). Splits: toy/shop = dev, rides/saas = test (A8). Seed = stable hash of the id.

Usage:
    python scripts/build_incidents.py --pipelines shop rides saas \
        --out-incidents incidents --out-workspaces workspaces \
        [--limit-per-class N] [--only <id>] [--jobs N] [--cards [--knowledge knowledge]]
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import sys
import time
import traceback
from collections import Counter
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
SPLITS = {"toy": "dev", "shop": "dev", "rides": "test", "saas": "test"}


def stable_seed(incident_id: str) -> int:
    return int(hashlib.sha1(incident_id.encode()).hexdigest()[:8], 16)


def missing_injectors() -> list[str]:
    from lineage_lens.sim.injectors import INJECTOR_NAMES

    out = []
    for name in INJECTOR_NAMES:
        try:
            importlib.import_module(f"lineage_lens.sim.injectors.{name}")
        except ModuleNotFoundError:
            out.append(name)
    return out


def plan_specs(pipelines: list[str], limit_per_class: int | None = None,
               only: str | None = None) -> list[dict[str, Any]]:
    """IncidentSpec dicts for every candidate, in a stable order."""
    from lineage_lens.sim.injectors import candidates

    specs = []
    for p in pipelines:
        counter: Counter[str] = Counter()
        for injector, params, fault_type in candidates(p):
            counter[fault_type] += 1
            n = counter[fault_type]
            if limit_per_class is not None and n > limit_per_class:
                continue
            iid = f"{p}-{fault_type}-{n:03d}"
            if only is not None and iid != only:
                continue
            specs.append({
                "incident_id": iid, "pipeline": p, "split": SPLITS[p],
                "fault_type": fault_type, "injector": injector, "params": params,
                "seed": stable_seed(iid),
            })
    return specs


def build_one(spec_dict: dict[str, Any], out_incidents: str, out_workspaces: str
              ) -> dict[str, Any]:
    """Build one incident. Returns {"incident_id", "ok", "error", "seconds"}."""
    from lineage_lens.schemas import IncidentSpec
    from lineage_lens.sim.injectors import get_injector
    from lineage_lens.sim.runner import build_workspace, write_incident

    t0 = time.time()
    spec = IncidentSpec.model_validate(spec_dict)
    res: dict[str, Any] = {"incident_id": spec.incident_id, "pipeline": spec.pipeline,
                           "fault_type": spec.fault_type, "ok": False, "error": None}
    try:
        br = build_workspace(spec, PIPELINE_DIRS[spec.pipeline], Path(out_workspaces),
                             get_injector(spec.injector))
        if br.alert is None:
            res["error"] = "no alert raised on day 2"
        elif br.gold is None:
            res["error"] = (f"alert on {br.alert.failing_node} is not downstream of root "
                            f"{br.plan.root_cause_component if br.plan else '?'}")
        else:
            d = write_incident(spec, br.gold, Path(out_incidents))
            (d / "plan.json").write_text(br.plan.model_dump_json(indent=2))
            res["ok"] = True
    except Exception as e:
        res["error"] = f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"
    res["seconds"] = round(time.time() - t0, 1)
    return res


def count_table(results: list[dict[str, Any]]) -> str:
    pipelines = sorted({r["pipeline"] for r in results})
    faults = sorted({r["fault_type"] for r in results})
    ok = Counter((r["pipeline"], r["fault_type"]) for r in results if r["ok"])
    width = max([len("fault_type")] + [len(f) for f in faults])
    lines = [f"{'fault_type':<{width}}  " + "  ".join(f"{p:>6}" for p in pipelines)]
    for f in faults:
        lines.append(f"{f:<{width}}  " + "  ".join(f"{ok[(p, f)]:>6}" for p in pipelines))
    lines.append(f"{'TOTAL':<{width}}  " + "  ".join(
        f"{sum(ok[(p, f)] for f in faults):>6}" for p in pipelines))
    return "\n".join(lines)


def run_jobs(fn, items: list[tuple], jobs: int) -> list[Any]:
    if jobs <= 1:
        return [fn(*it) for it in items]
    with ProcessPoolExecutor(max_workers=jobs) as ex:
        futs = [ex.submit(fn, *it) for it in items]
        return [f.result() for f in futs]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pipelines", nargs="+", default=["shop", "rides", "saas"],
                    choices=sorted(PIPELINE_DIRS))
    ap.add_argument("--out-incidents", type=Path, default=REPO / "incidents")
    ap.add_argument("--out-workspaces", type=Path, default=REPO / "workspaces")
    ap.add_argument("--limit-per-class", type=int, default=None)
    ap.add_argument("--only", default=None, help="build only this incident id")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--cards", action="store_true",
                    help="also write case cards for dev incidents")
    ap.add_argument("--knowledge", type=Path, default=REPO / "knowledge",
                    help="knowledge dir for --cards (cards go to <knowledge>/case_cards/)")
    args = ap.parse_args(argv)

    missing = missing_injectors()
    if missing:
        print(f"skipping injectors whose module is not present yet: {', '.join(missing)}")
    specs = plan_specs(args.pipelines, args.limit_per_class, args.only)
    if not specs:
        print("no candidates to build")
        return 1
    print(f"building {len(specs)} incidents with {args.jobs} job(s)", flush=True)

    t0 = time.time()
    items = [(s, str(args.out_incidents), str(args.out_workspaces)) for s in specs]
    results = run_jobs(build_one, items, args.jobs)
    elapsed = time.time() - t0

    failed = [r for r in results if not r["ok"]]
    for r in results:
        status = "ok  " if r["ok"] else "FAIL"
        print(f"{status} {r['incident_id']} ({r['seconds']}s)")
    for r in failed:
        print(f"\n{r['incident_id']}: {r['error']}")
    print()
    print(count_table(results))
    print(f"\n{len(results) - len(failed)}/{len(results)} built in {elapsed:.0f}s "
          f"({elapsed / len(results):.1f}s per incident wall-clock, "
          f"{sum(r['seconds'] for r in results) / len(results):.1f}s per incident per worker)")

    if args.cards:
        from lineage_lens.sim.cards import write_case_cards

        written = write_case_cards(args.out_incidents, args.out_workspaces, args.knowledge)
        print(f"wrote {len(written)} case cards to {args.knowledge / 'case_cards'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
