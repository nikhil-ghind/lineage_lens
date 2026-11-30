"""Score saved RunTrace files into a scores CSV (one RunScores row per run)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

from lineage_lens.eval.loading import (
    load_gold,
    load_graph,
    load_spec,
    resolve_incident_dir,
    resolve_workspace,
)
from lineage_lens.eval.metrics import score_run, scores_frame
from lineage_lens.schemas import RunTrace

PATH_RULE = """\
path rule:
  For a run with incident_id X, the incident dir is <incidents>/X/ (holding incident.yaml
  and gold.yaml); if that does not exist, <incidents>/ itself is used when its
  incident.yaml has incident_id X. Likewise the workspace is <workspaces>/X/ (holding
  observable/), else <workspaces>/ itself. So the toy fixture works directly:
    score.py --runs tests/fixtures/sample_run.json \\
      --incidents tests/fixtures/toy_incident/incident \\
      --workspaces tests/fixtures/toy_incident/workspace --out scores.csv
"""


def _run_files(runs: Path) -> list[Path]:
    return [runs] if runs.is_file() else sorted(runs.rglob("*.json"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, epilog=PATH_RULE, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--runs", type=Path, required=True,
                    help="directory searched recursively for RunTrace *.json (or one file)")
    ap.add_argument("--incidents", type=Path, required=True, help="incidents directory")
    ap.add_argument("--workspaces", type=Path, required=True, help="workspaces directory")
    ap.add_argument("--out", type=Path, required=True, help="output scores CSV")
    args = ap.parse_args(argv)

    cache: dict[str, tuple] = {}
    rows = []
    for f in _run_files(args.runs):
        trace = RunTrace.model_validate_json(f.read_text())
        iid = trace.incident_id
        if iid not in cache:
            inc = resolve_incident_dir(args.incidents, iid)
            cache[iid] = (load_gold(inc), load_spec(inc),
                          load_graph(resolve_workspace(args.workspaces, iid)))
        rows.append(score_run(trace, *cache[iid]))
    if not rows:
        print(f"no run files found under {args.runs}", file=sys.stderr)
        return 1
    df: pd.DataFrame = scores_frame(rows)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(args.out, index=False)
    print(f"scored {len(df)} runs -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
