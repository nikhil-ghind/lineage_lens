"""Validate benchmark cases by execution (break, confirm failure, fix, rerun, assert).

    uv run python -m benchmark.validate --all
    uv run python -m benchmark.validate orders_c01 -v

Rebuilds every case from its spec in a scratch folder. Does not read visible/.
Also checks that the committed label.json equals the label derived from this run.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from benchmark.casework import CASES_DIR, Check, load_label, load_spec, run_case, validate_run


def validate_case(case_dir: Path) -> list[Check]:
    spec = load_spec(case_dir)
    stored = load_label(case_dir) if (case_dir / "hidden" / "label.json").exists() else None
    with tempfile.TemporaryDirectory(prefix="ll_") as tmp:
        cr = run_case(spec, Path(tmp), with_fix=True)
        checks = validate_run(cr, stored)
    if stored is None:
        checks.append(Check("stored label exists", False, "run build_case first"))
    return checks


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    ids = sorted(p.name for p in CASES_DIR.iterdir() if (p / "hidden" / "spec.json").exists()) if args.all else args.cases
    all_ok = True
    for cid in ids:
        checks = validate_case(CASES_DIR / cid)
        ok = all(c.ok for c in checks)
        all_ok &= ok
        print(f"{cid}: {'PASS' if ok else 'FAIL'} ({sum(c.ok for c in checks)}/{len(checks)} checks)")
        for c in checks:
            if args.verbose or not c.ok:
                print(f"    [{'ok' if c.ok else 'FAIL'}] {c.name}  {c.detail}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
