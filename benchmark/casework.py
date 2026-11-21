"""Build and validate benchmark cases by execution.

One case = one hand-written spec (hidden/spec.json). Everything else is derived
by actually running the pipeline:

  1. clean workspace: generated data + dbt project + default run config
  2. baseline run   : yesterday's data, clean code and config, fresh warehouse  (last success)
  3. broken run     : today's data with the fault injected, on top of the baseline warehouse
  4. fixed run      : broken workspace + reference fix, on top of the baseline warehouse

Validation checks that the broken run fails exactly as the spec says, every
expected evidence item holds, the fixed run passes, and the hidden assertions
return no rows on the fixed warehouse.
"""

from __future__ import annotations

import difflib
import importlib
import json
import re
import shutil
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import duckdb

from benchmark.build_corpus import relevant_doc_ids
from benchmark import distractors as dx
from benchmark.faults import INJECTORS
from benchmark.faults.base import Workspace
from benchmark.label import OFF_GRAPH_PREFIX, Distractor, Evidence, Fix, Label, canary_for
from benchmark.orchestrator import OrchestratedRun, default_run_config, orchestrate, scheduled_for
from benchmark.pipeline import PROJECTS_DIR, schema_snapshot
from lineage.graph import blast_radius, causal_path, load_graph, resolve, upstream

CASES_DIR = Path(__file__).resolve().parent / "cases"
PROJECT_IGNORE = shutil.ignore_patterns("generate.py", "__pycache__", "target", "logs", "*.duckdb")


def load_spec(case_dir: Path) -> dict:
    return json.loads((Path(case_dir) / "hidden" / "spec.json").read_text())


@dataclass
class CaseRun:
    spec: dict
    root: Path
    clean: Workspace
    broken_ws: Workspace
    baseline: OrchestratedRun
    broken: OrchestratedRun
    baseline_dir: Path
    broken_dir: Path
    fixed_ws: Workspace | None = None
    fixed: OrchestratedRun | None = None
    fixed_dir: Path | None = None
    fix_kind: str | None = None
    fix_description: str | None = None
    distractor_only: OrchestratedRun | None = None
    graph: object = field(default=None, repr=False)

    @property
    def injector(self):
        return INJECTORS[self.spec["fault"]["type"]]

    @property
    def params(self) -> dict:
        return self.spec["fault"]["params"]

    @property
    def distractors(self) -> list[dict]:
        return self.spec.get("distractors", [])


def _run(ws: Workspace, project: str, work: Path, scheduled_at, base_db: Path | None) -> OrchestratedRun:
    work.mkdir(parents=True)
    if base_db is not None:
        shutil.copyfile(base_db, work / "warehouse.duckdb")
    return orchestrate(project, ws.project_dir, ws.data_dir, work, ws.run_config(), scheduled_at, fresh=base_db is None)


def run_case(spec: dict, root: Path, with_fix: bool = True) -> CaseRun:
    """Execute baseline, broken and (optionally) fixed runs under `root` (a scratch folder)."""
    root = Path(root)
    project = spec["topology"]
    run_date = date.fromisoformat(spec["run_date"])
    gen = importlib.import_module(f"benchmark.projects.{project}.generate")

    clean = Workspace(root / "ws0")
    gen.generate(clean.data_dir, seed=spec["seed"], run_date=run_date)
    shutil.copytree(PROJECTS_DIR / project, clean.project_dir, ignore=PROJECT_IGNORE)
    clean.write_run_config(default_run_config(project))

    prev = Workspace(root / "ws_prev")
    prev.root.mkdir()
    gen.previous_day(clean.data_dir, prev.data_dir, run_date)
    shutil.copytree(clean.project_dir, prev.project_dir)
    shutil.copyfile(clean.config_path, prev.config_path)
    baseline_dir = root / "r0"
    baseline = _run(prev, project, baseline_dir, scheduled_for(run_date - timedelta(days=1)), None)
    if baseline.result.returncode != 0:
        raise RuntimeError(f"baseline run failed: {baseline.result.failed}")

    injector = INJECTORS[spec["fault"]["type"]]
    params = spec["fault"]["params"]
    broken_ws = clean.copy_to(root / "ws1")
    injector.inject(broken_ws, params)
    for d in spec.get("distractors", []):
        dx.apply(broken_ws, d)
    broken_dir = root / "r1"
    broken = _run(broken_ws, project, broken_dir, scheduled_for(run_date), baseline_dir / "warehouse.duckdb")

    cr = CaseRun(spec, root, clean, broken_ws, baseline, broken, baseline_dir, broken_dir)
    cr.graph = load_graph(broken.result.manifest_path)

    if spec.get("distractors"):
        # Harmlessness proof: the distractors alone, without the fault, must build and pass.
        d_ws = clean.copy_to(root / "ws_d")
        for d in spec["distractors"]:
            dx.apply(d_ws, d)
        cr.distractor_only = _run(d_ws, project, root / "r_d", scheduled_for(run_date), baseline_dir / "warehouse.duckdb")

    if with_fix:
        cr.fixed_ws = broken_ws.copy_to(root / "ws2")
        cr.fix_kind, cr.fix_description = injector.fix(cr.fixed_ws, clean, params)
        cr.fixed_dir = root / "r2"
        cr.fixed = _run(cr.fixed_ws, project, cr.fixed_dir, scheduled_for(run_date), baseline_dir / "warehouse.duckdb")
    return cr


# ---------------------------------------------------------------- ground truth

def _node(g, name: str) -> str:
    return name if name.startswith(OFF_GRAPH_PREFIX) else resolve(g, name)


def expected_failures(cr: CaseRun) -> set[str]:
    return {resolve(cr.graph, n) for n in cr.spec["expected_failures"]}


def build_label(cr: CaseRun) -> Label:
    spec, g = cr.spec, cr.graph
    parts = cr.injector.describe(cr.params, date.fromisoformat(spec["run_date"]))
    root = _node(g, parts["root_cause"])
    primary = resolve(g, spec["primary_symptom"])
    on_graph = not root.startswith(OFF_GRAPH_PREFIX)
    if on_graph:
        path = causal_path(g, root, primary)
        if path is None:
            raise ValueError(f"{spec['case_id']}: no lineage path from {root} to {primary}")
        radius = sorted(blast_radius(g, root))
    else:
        path, radius = [root, primary], []
    evidence = []
    for e in parts["evidence"]:
        e = dict(e)
        if e["kind"] in ("model_error", "test_failure", "code_diff"):
            e["node"] = resolve(g, e["node"])
        evidence.append(Evidence(**e))
    up = upstream(g, primary) | {primary}
    distractors = []
    for i, d in enumerate(cr.distractors, 1):
        target = _node(g, dx.touches(d)[0])
        ev = dict(dx.evidence(d, i))
        if ev["kind"] == "code_diff":
            ev["node"] = resolve(g, ev["node"])
        hyp, why = dx.describe(d)
        distractors.append(Distractor(kind=d["kind"], target=target, on_path=target in up,
                                      hypothesis=hyp, benign_because=why, evidence=Evidence(**ev)))
    return Label(
        case_id=spec["case_id"],
        topology=spec["topology"],
        canary=canary_for(spec["case_id"]),
        run_date=spec["run_date"],
        fault_type=spec["fault"]["type"],
        root_cause=root,
        root_cause_on_graph=on_graph,
        symptom_nodes=sorted(expected_failures(cr)),
        primary_symptom=primary,
        causal_path=path,
        blast_radius=radius,
        evidence=evidence,
        alternatives=parts["alternatives"],
        relevant_doc_ids=relevant_doc_ids(spec["case_id"], spec["topology"], spec["fault"]["type"], root),
        distractors=distractors,
    )


def assertions(cr: CaseRun) -> list[str]:
    return cr.injector.describe(cr.params, date.fromisoformat(cr.spec["run_date"]))["assertions"]


def _text_diff(a: Workspace, b: Workspace) -> str:
    fa, fb = a.files(), b.files()
    chunks = []
    for rel in sorted(set(fa) | set(fb)):
        if rel.startswith("data/") or fa.get(rel) == fb.get(rel):
            continue
        chunks.extend(difflib.unified_diff(
            fa.get(rel, b"").decode().splitlines(keepends=True),
            fb.get(rel, b"").decode().splitlines(keepends=True),
            fromfile=f"a/{rel}", tofile=f"b/{rel}",
        ))
    return "".join(chunks)


def build_fix(cr: CaseRun) -> Fix:
    patch = _text_diff(cr.broken_ws, cr.fixed_ws) or None
    return Fix(
        case_id=cr.spec["case_id"],
        canary=canary_for(cr.spec["case_id"]),
        kind=cr.fix_kind,
        description=cr.fix_description,
        patch=patch,
    )


# ---------------------------------------------------------------- evidence checks

def _query(db: Path, sql: str) -> list[tuple]:
    con = duckdb.connect(str(db), read_only=True)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _code(manifest_path: Path, uid: str) -> str | None:
    node = json.loads(Path(manifest_path).read_text())["nodes"].get(uid)
    return node["raw_code"] if node else None


def check_evidence(ev: Evidence, cr: CaseRun) -> tuple[bool, str]:
    """Does this evidence item hold on the broken run? Returns (ok, detail)."""
    run, run_dir = cr.broken, cr.broken_dir
    if ev.kind in ("model_error", "test_failure"):
        status = run.result.statuses.get(ev.node)
        want = "error" if ev.kind == "model_error" else "fail"
        return status == want, f"status={status}"
    if ev.kind == "log_match":
        text = (run_dir / "logs_out" / ev.log).read_text()
        m = re.search(ev.pattern, text)
        return (m is not None) == (ev.expect != "absent"), m.group(0) if m else "no match"
    if ev.kind == "sql_check":
        rows = _query(run_dir / "warehouse.duckdb", ev.query)
        return (len(rows) > 0) == (ev.expect == "rows"), f"{len(rows)} rows"
    if ev.kind == "schema_diff":
        before = schema_snapshot(cr.baseline_dir / "warehouse.duckdb").get(ev.table, {}).get("columns", {})
        after = schema_snapshot(run_dir / "warehouse.duckdb").get(ev.table, {}).get("columns", {})
        b, a = before.get(ev.column), after.get(ev.column)
        if b and not a:
            got = "removed"
        elif a and not b:
            got = "added"
        elif a != b:
            got = "type_changed"
        else:
            got = "unchanged"
        return got == ev.expect, f"{b} -> {a} ({got})"
    if ev.kind == "code_diff":
        before = _code(cr.baseline.result.manifest_path, ev.node)
        after = _code(run.result.manifest_path, ev.node)
        got = "unchanged" if before == after else "changed"
        return got == ev.expect, got
    if ev.kind == "config_diff":
        before = cr.clean.run_config().get(ev.key)
        after = cr.broken_ws.run_config().get(ev.key)
        got = "unchanged" if before == after else "changed"
        return got == ev.expect, f"{before} -> {after} ({got})"
    raise ValueError(ev.kind)


# ---------------------------------------------------------------- validation

@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


def validate_run(cr: CaseRun, stored_label: Label | None = None) -> list[Check]:
    checks: list[Check] = []
    expected = expected_failures(cr)
    got = set(cr.broken.result.errored)
    checks.append(Check("broken run fails", cr.broken.result.returncode != 0, f"exit={cr.broken.result.returncode}"))
    checks.append(Check(
        "fails exactly as specified", got == expected,
        f"unexpected={sorted(got - expected)} missing={sorted(expected - got)}",
    ))
    label = build_label(cr)
    all_evidence = label.evidence + [d.evidence for d in label.distractors]
    for ev in all_evidence:
        ok, detail = check_evidence(ev, cr)
        checks.append(Check(f"evidence {ev.id} {ev.kind} holds on broken", ok, detail))
    if cr.distractors:
        r = cr.distractor_only.result
        checks.append(Check("distractors alone build and pass", r.returncode == 0 and not r.failed,
                            f"exit={r.returncode} failed={sorted(r.failed)}"))

    fixed_db = cr.fixed_dir / "warehouse.duckdb"
    checks.append(Check(
        "fixed run passes", cr.fixed.result.returncode == 0 and not cr.fixed.result.failed,
        f"exit={cr.fixed.result.returncode} failed={cr.fixed.result.failed}",
    ))
    for i, sql in enumerate(assertions(cr), 1):
        rows = _query(fixed_db, sql)
        checks.append(Check(f"hidden assertion {i} passes on fixed", not rows, f"{len(rows)} rows"))
    for ev in all_evidence:
        if ev.kind == "sql_check" and ev.expect_fixed != "any":
            rows = _query(fixed_db, ev.query)
            ok = (len(rows) > 0) == (ev.expect_fixed == "rows")
            checks.append(Check(f"evidence {ev.id} on fixed is {ev.expect_fixed}", ok, f"{len(rows)} rows"))
    if stored_label is not None:
        checks.append(Check("stored label matches execution", stored_label == label))
    return checks


# ---------------------------------------------------------------- export

VISIBLE_RUN_FILES = {
    "manifest.json": "target/manifest.json",
    "run_results.json": "target/run_results.json",
    "logs/orchestrator.log": "logs_out/orchestrator.log",
    "logs/dbt_build.log": "logs_out/dbt_build.log",
}
DEPLOY_ROOT = "/srv/dataplatform"


def _scrub(text: str, root: Path) -> str:
    """Replace scratch-folder paths with a fixed deploy path (neutral and reproducible)."""
    for r in sorted({str(root), str(root.resolve())}, key=len, reverse=True):
        text = text.replace(r, DEPLOY_ROOT)
    return text


def _export_run(cr: CaseRun, ws: Workspace, run_dir: Path, dest: Path) -> None:
    for name, rel in VISIBLE_RUN_FILES.items():
        out = dest / name
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(_scrub((run_dir / rel).read_text(), cr.root))
    shutil.copyfile(ws.config_path, dest / "run_config.json")


def make_alert(cr: CaseRun) -> dict:
    run = cr.broken
    results = {r["unique_id"]: r for r in run.result.run_results.get("results", [])}
    return {
        "alert_id": f"alert-{run.run_id}",
        "source": "orchestrator",
        "dag_id": cr.broken_ws.run_config()["dag_id"],
        "run_id": run.run_id,
        "scheduled_at": run.scheduled_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "failed_at": run.finished_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run_date": run.run_date.isoformat(),
        "failed_task": "dbt_build",
        "failures": [
            {"node": uid, "status": status, "message": (results[uid].get("message") or "")[:500]}
            for uid, status in sorted(run.result.errored.items())
        ],
        "skipped_nodes": len(run.result.skipped),
    }


def export_visible(cr: CaseRun, dest: Path) -> None:
    """Everything an investigator may see. Nothing from the spec, label or fix goes here."""
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    _export_run(cr, cr.broken_ws, cr.broken_dir, dest)
    shutil.copyfile(cr.broken_dir / "warehouse.duckdb", dest / "warehouse.duckdb")
    (dest / "alert.json").write_text(json.dumps(make_alert(cr), indent=2) + "\n")
    hist = dest / "history" / "last_success"
    _export_run(cr, Workspace(cr.root / "ws_prev"), cr.baseline_dir, hist)
    snap = schema_snapshot(cr.baseline_dir / "warehouse.duckdb")
    (hist / "schema_snapshot.json").write_text(json.dumps(snap, indent=2) + "\n")


def write_hidden(cr: CaseRun, hidden_dir: Path) -> None:
    hidden_dir = Path(hidden_dir)
    canary = canary_for(cr.spec["case_id"])
    label = build_label(cr)
    (hidden_dir / "label.json").write_text(label.model_dump_json(indent=2) + "\n")
    (hidden_dir / "fix.json").write_text(build_fix(cr).model_dump_json(indent=2) + "\n")
    sql = [f"-- {canary}", "-- Each query must return zero rows after the reference fix."]
    sql += [s + ";" for s in assertions(cr)]
    (hidden_dir / "assertions.sql").write_text("\n".join(sql) + "\n")


def load_label(case_dir: Path) -> Label:
    return Label.model_validate_json((Path(case_dir) / "hidden" / "label.json").read_text())
