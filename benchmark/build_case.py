"""Build benchmark cases from their specs.

    uv run python -m benchmark.build_case orders_c01 [orders_c02 ...]
    uv run python -m benchmark.build_case --all

Writes cases/<id>/visible/ (what the agent sees) and the generated hidden files
(label.json, fix.json, assertions.sql) next to the hand-written hidden/spec.json.
Refuses to write anything if the broken run does not fail as the spec says.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from benchmark.casework import CASES_DIR, export_visible, load_spec, run_case, validate_run, write_hidden


def build_one(case_dir: Path) -> bool:
    spec = load_spec(case_dir)
    with tempfile.TemporaryDirectory(prefix="ll_") as tmp:
        cr = run_case(spec, Path(tmp), with_fix=True)
        checks = validate_run(cr)
        bad = [c for c in checks if not c.ok]
        if bad:
            for c in bad:
                print(f"  FAIL {c.name}: {c.detail}")
            return False
        export_visible(cr, case_dir / "visible")
        write_hidden(cr, case_dir / "hidden")
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", nargs="*")
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args(argv)
    ids = sorted(p.name for p in CASES_DIR.iterdir() if (p / "hidden" / "spec.json").exists()) if args.all else args.cases
    ok = True
    for cid in ids:
        good = build_one(CASES_DIR / cid)
        print(f"{cid}: {'built' if good else 'NOT BUILT'}")
        ok &= good
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
