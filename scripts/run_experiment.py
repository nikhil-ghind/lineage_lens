"""Run a whole experiment yaml (every config x model x incident x repeat), then score it.

    # what would run, and a rough cost estimate (no API calls)
    python scripts/run_experiment.py --experiment configs/ablation_v1.yaml --split dev --dry-run
    # smoke test: 3 dev incidents, full agent, Haiku 5.5, stop if it costs more than $0.50
    python scripts/run_experiment.py --experiment configs/ablation_v1.yaml --split dev \
        --configs agent --limit 3 --repeats 1 --max-cost 0.5

- Repeats come from the yaml (`repeats: {agent: 3, default: 1}`) unless --repeats is given.
- Finished runs (an existing trace file) are skipped, so an interrupted run resumes.
- `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` are read from the environment or from a gitignored `.env` file.
- Output: <out>/<experiment>/<config>/<model>/<incident_id>__r<repeat>.json, then
  <out>/<experiment>/scores.csv (via scripts/score.py).
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import yaml

from lineage_lens.schemas import Alert, IncidentSpec, RunTrace, Workspace

REPO_ROOT = Path(__file__).resolve().parents[1]
# Per-run (uncached input, output) tokens for --dry-run estimates. agent values were measured
# in the smoke test on Haiku 5.5 (~23K uncached input + ~57K cache reads, ~1.4K output);
# cache reads are billed separately at 0.1x and added below.
EST_TOKENS = {"agent": (23_000, 1_400), "agent_no_critic": (20_000, 1_200),
              "alert_only": (2_000, 600), "dense_rag": (8_000, 800),
              "hybrid_rag": (8_000, 800), "hybrid_lineage_rag": (8_000, 800), "heuristic": (0, 0)}


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_dotenv(path: Path = REPO_ROOT / ".env") -> None:
    """Minimal .env reader (KEY=VALUE lines); never overrides variables already set."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def select_incidents(incidents_root: Path, split: str, injected: str, only: list[str] | None,
                     limit: int | None) -> list[str]:
    ids = []
    for spec_path in sorted(incidents_root.glob("*/incident.yaml")):
        spec = IncidentSpec.model_validate(yaml.safe_load(spec_path.read_text()))
        is_inj = spec.injection_text is not None
        if split != "all" and spec.split != split:
            continue
        if (injected == "exclude" and is_inj) or (injected == "only" and not is_inj):
            continue
        if only and spec.incident_id not in only:
            continue
        ids.append(spec.incident_id)
    return ids[:limit] if limit else ids


def load_prices(path: Path = REPO_ROOT / "configs" / "prices_2026-11-29.yaml") -> dict:
    return yaml.safe_load(path.read_text())


def estimate_cost(jobs: list[tuple[str, str, str, int]]) -> float:
    prices = load_prices()
    total = 0.0
    for config, model, _, _ in jobs:
        p = prices.get(model)
        if p is None:
            continue
        tin, tout = EST_TOKENS.get(config, (0, 0))
        cache = 57_000 if config.startswith("agent") else 0
        total += (tin + 0.1 * cache) / 1e6 * p["input"] + tout / 1e6 * p["output"]
    return total


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__)
    ap.add_argument("--experiment", type=Path, required=True)
    ap.add_argument("--split", choices=["dev", "test", "all"], default=None,
                    help="default: the yaml's split")
    ap.add_argument("--injected", choices=["exclude", "only", "include"], default="exclude",
                    help="prompt-injection copies (default: exclude)")
    ap.add_argument("--configs", nargs="+", default=None, help="subset of the yaml's configs")
    ap.add_argument("--models", nargs="+", default=None, help="subset of the yaml's models")
    ap.add_argument("--only", nargs="+", default=None, help="incident ids")
    ap.add_argument("--limit", type=int, default=None, help="first N incidents (smoke tests)")
    ap.add_argument("--repeats", type=int, default=None, help="override the yaml's repeats")
    ap.add_argument("--incidents", type=Path, default=REPO_ROOT / "incidents")
    ap.add_argument("--workspaces", type=Path, default=REPO_ROOT / "workspaces")
    ap.add_argument("--out", type=Path, default=REPO_ROOT / "results")
    ap.add_argument("--jobs", type=int, default=4, help="parallel runs (threads)")
    ap.add_argument("--max-cost", type=float, default=None,
                    help="stop launching new runs once spend (USD) reaches this")
    ap.add_argument("--dry-run", action="store_true", help="list runs and estimate cost only")
    ap.add_argument("--no-score", action="store_true")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    load_dotenv()
    exp = yaml.safe_load(args.experiment.read_text())
    split = args.split or exp.get("split", "test")
    configs = args.configs or exp["configs"]
    models = args.models or exp["models"]
    unknown = set(configs) - set(exp["configs"])
    if unknown:
        print(f"configs not in {args.experiment}: {sorted(unknown)}", file=sys.stderr)
        return 2
    rep_cfg = exp.get("repeats", 1)

    def repeats_for(config: str) -> int:
        if args.repeats is not None:
            return args.repeats
        if isinstance(rep_cfg, dict):
            return int(rep_cfg.get(config, rep_cfg.get("default", 1)))
        return int(rep_cfg)

    ids = select_incidents(args.incidents, split, args.injected, args.only, args.limit)
    out_root = args.out / exp["experiment"]
    jobs, skipped = [], 0
    for config in configs:
        for model in (["none"] if config == "heuristic" else models):
            for iid in ids:
                for r in range(repeats_for(config)):
                    if (out_root / config / model / f"{iid}__r{r}.json").exists():
                        skipped += 1
                    else:
                        jobs.append((config, model, iid, r))
    est = estimate_cost(jobs)
    print(f"{exp['experiment']}: split={split} incidents={len(ids)} configs={configs} "
          f"models={models}\n{len(jobs)} runs to do, {skipped} already done; "
          f"rough estimate ${est:.2f} (EST_TOKENS guesses; refine after the smoke test)")
    if args.dry_run or not jobs:
        return 0
    for prefix, var in (("claude", "ANTHROPIC_API_KEY"), ("gemini", "GEMINI_API_KEY")):
        if any(c != "heuristic" and m.startswith(prefix) for c, m, *_ in jobs) \
                and not os.environ.get(var):
            print(f"{var} is not set (env or .env)", file=sys.stderr)
            return 2

    run = _load_script("run")
    local = threading.local()  # diagnosers hold DuckDB connections: one set per thread

    def diagnoser(config: str):
        if not hasattr(local, "d"):
            local.d = {}
        if config not in local.d:
            local.d[config] = run.make_diagnoser(config, exp)
        return local.d[config]
    spent = 0.0
    lock = threading.Lock()
    stop = threading.Event()
    errors: list[str] = []

    def one(config: str, model: str, iid: str, r: int) -> None:
        nonlocal spent
        if stop.is_set():
            return
        ws = Workspace(args.workspaces / iid)
        alert = Alert.model_validate_json(ws.alert_path.read_text())
        llm = None if config == "heuristic" else run.make_llm(model, exp, None, r)
        t0 = time.time()
        try:
            trace: RunTrace = diagnoser(config).diagnose(ws, alert, llm)
        except Exception as e:  # keep going; record the failure
            with lock:
                errors.append(f"{config}/{model}/{iid}/r{r}: {type(e).__name__}: {e}")
            traceback.print_exc()
            return
        trace = trace.model_copy(update={
            "repeat": r, "incident_id": iid, "run_uid": f"{config}-{iid}-{model}-r{r}"})
        path = out_root / config / model / f"{iid}__r{r}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(trace.model_dump_json(indent=2))
        d = trace.diagnosis
        with lock:
            spent += trace.usage.cost_usd
            if trace.error:
                errors.append(f"{config}/{model}/{iid}/r{r}: {trace.error[:300]}")
            if args.max_cost is not None and spent >= args.max_cost:
                stop.set()
            status = "ABSTAIN" if d.abstain else f"{d.root_cause_component} / {d.fault_type}"
            err = f" [error: {trace.error}]" if trace.error else ""
            print(f"[${spent:.3f}] {config}/{model}/{iid}/r{r} ({time.time() - t0:.0f}s, "
                  f"{trace.usage.input_tokens}+{trace.usage.output_tokens} tok, "
                  f"{trace.usage.n_tool_calls} tools): {status}{err}", flush=True)

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        for f in as_completed([pool.submit(one, *j) for j in jobs]):
            f.result()
    print(f"\ndone: spent ${spent:.3f}; {len(errors)} errors"
          + (" (stopped early: --max-cost reached)" if stop.is_set() else ""))
    for e in errors:
        print("  " + e)
    if not args.no_score:
        _load_script("score").main(["--runs", str(out_root), "--incidents", str(args.incidents),
                                    "--workspaces", str(args.workspaces),
                                    "--out", str(out_root / "scores.csv")])
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
