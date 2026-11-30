"""The 2-day incident runner (BUILD_PLAN.md §3.2, docs/workspace_format.md).

    build_workspace(spec, pipeline_dir, out_root, injector) -> BuildResult
    rerun_day2(ws, plan, scratch) -> RunRecord
    write_incident(spec, gold, incidents_root) -> Path

Randomness: day-N raw data uses default_rng([seed, N]), day-N mutations use
default_rng([seed, N, 1]), the injector gets default_rng(seed) and the distractor change
uses default_rng([seed, 3]). So re-running day 2 without the plan regenerates exactly the
same day-2 batch, minus the fault.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import yaml

from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import (
    Alert,
    ChangeEntry,
    ExtractFault,
    FaultPlan,
    FilePatch,
    Gold,
    IncidentSpec,
    Injector,
    PipelineSpec,
    RunRecord,
    Workspace,
)
from lineage_lens.sim.alert import choose_alert
from lineage_lens.sim.common import DAYS, LogWriter, ts
from lineage_lens.sim.dbt import node_results, normalize_manifest, run_dbt
from lineage_lens.sim.extract import load_day, task_id
from lineage_lens.sim.generator import GeneratorState, generate_day, load_pipeline_spec
from lineage_lens.sim.gold import make_gold
from lineage_lens.sim.monitors import run_monitors

STATE_DIR = "state_day1"   # under the workspace root; NOT observable
_IGNORE = shutil.ignore_patterns("target", "logs", "dbt_packages", ".user.yml")


@dataclass
class BuildResult:
    workspace: Workspace
    plan: FaultPlan | None
    alert: Alert | None
    gold: Gold | None


@dataclass
class _DayOutput:
    run: RunRecord
    manifest: dict[str, Any]
    node_times: dict[str, datetime]


# --------------------------------------------------------------------------- snapshots
def lineage_extras(spec: PipelineSpec) -> dict[str, Any]:
    tasks = [(task_id(spec.name, t.name), t.name) for t in spec.raw_tables]
    return {
        "nodes": [{"id": tid, "type": "extract_task", "name": f"extract_{t}"} for tid, t in tasks],
        "edges": [{"src": tid, "dst": f"source.{spec.name}.raw.{t}", "type": "produces"}
                  for tid, t in tasks],
    }


def _write_json(path: Path, obj: Any, indent: int | None = 2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=indent, sort_keys=True))


def snapshot_project(ws: Workspace, day: int, spec: PipelineSpec) -> None:
    """history/day{N}/config.json and models/**.sql: the project as used for day N's dbt build
    (contract v1.2; for day 2, after FilePatches and var_overrides)."""
    d = ws.snapshot_dir(day)
    project = ws.project_dir
    dbt_vars = yaml.safe_load((project / "dbt_project.yml").read_text()).get("vars") or {}
    config = {"dbt_vars": dbt_vars, "extract": {t.name: {"enabled": True} for t in spec.raw_tables}}
    _write_json(d / "config.json", config)
    if (d / "models").exists():
        shutil.rmtree(d / "models")
    for sql in sorted((project / "models").rglob("*.sql")):
        dst = d / "models" / sql.relative_to(project / "models")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(sql, dst)


def snapshot_schema(ws: Workspace, day: int) -> None:
    """history/day{N}/schema.json: every warehouse column (raw + main) after day N's extract
    and dbt build (contract v1.2)."""
    con = duckdb.connect(str(ws.warehouse_path), read_only=True)
    try:
        rows = con.execute(
            "select table_schema, table_name, column_name, data_type "
            "from information_schema.columns where table_catalog = current_database() "
            "order by 1, 2, ordinal_position"
        ).fetchall()
    finally:
        con.close()
    schema: dict[str, dict[str, str]] = {}
    for s, t, c, typ in rows:
        schema.setdefault(f"{s}.{t}", {})[c] = typ
    _write_json(ws.snapshot_dir(day) / "schema.json", schema)


# --------------------------------------------------------------------------- plan
def apply_project_changes(project: Path, plan: FaultPlan) -> None:
    """FilePatches, then var_overrides written into dbt_project.yml `vars:`."""
    for p in plan.file_patches:
        path = project / p.path
        text = path.read_text()
        if p.find == "":  # prepend (used by comment-only distractor edits)
            path.write_text(p.replace + text)
            continue
        if p.find not in text:
            raise ValueError(f"FilePatch: {p.find!r} not found in {p.path}")
        path.write_text(text.replace(p.find, p.replace))
    if plan.var_overrides:
        cfg_path = project / "dbt_project.yml"
        cfg = yaml.safe_load(cfg_path.read_text())
        cfg.setdefault("vars", {}).update(plan.var_overrides)
        cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False))


def distractor_change(incident_id: str, seed: int, manifest: dict[str, Any]) -> ChangeEntry:
    """One harmless docs change per incident, from a fixed template (A5)."""
    rng = np.random.default_rng([seed, 3])
    models = sorted((n for n in manifest.get("nodes", {}).values()
                     if n.get("resource_type") == "model"), key=lambda n: n["name"])
    node = models[int(rng.integers(0, len(models)))] if models else {"name": "models"}
    patch = node.get("patch_path") or "models/schema.yml"
    yml = patch.split("://", 1)[-1]
    author = ["dana@example.com", "lee@example.com", "sam@example.com"][int(rng.integers(0, 3))]
    return ChangeEntry(
        change_id="chg-" + hashlib.sha1(f"{incident_id}/docs".encode()).hexdigest()[:6],
        timestamp=ts(1, int(rng.integers(9, 18)), int(rng.integers(0, 60))),
        author=author,
        message=f"docs: clarify {node['name']} description",
        kind="docs",
        files=[yml],
    )


# --------------------------------------------------------------------------- distractors
_SQL_MESSAGES = [
    "refactor({m}): tidy column aliases",
    "chore({m}): reformat SQL, no logic change",
    "perf({m}): reorder CTEs for readability",
]
_VAR_DISTRACTORS = [
    ("report_timezone", "America/Los_Angeles", "config: set report_timezone for finance exports"),
    ("export_batch_size", 5000, "config: raise export_batch_size for the BI sync"),
    ("enable_audit_columns", True, "config: turn on audit columns for downstream exports"),
]


def _sibling_candidates(graph: LineageGraph, root: str | None) -> tuple[list[str], list[str]]:
    """(models, raw tables) that feed the same downstream nodes as `root` but are off its path.

    These are red herrings an agent must rule out: upstream of the likely alert, yet not
    the cause. Falls back to every model/table when there is no root (healthy runs).
    """
    models = [n for n in graph.nodes if graph.node(n).type == "model"]
    sources = [n for n in graph.nodes if graph.node(n).type == "source"]
    if root is None or root not in graph:
        return models, [s.split(".")[-1] for s in sources]
    down = set(graph.downstream(root))
    near = set(graph.upstream(root)) | {root} | down
    fed = set()
    for d in down:
        fed.update(graph.upstream(d))
    siblings = sorted(fed - near)
    sib_models = [n for n in siblings if graph.node(n).type == "model"] or \
        [m for m in models if m not in near]
    sib_sources = [n for n in siblings if graph.node(n).type == "source"] or \
        [s for s in sources if s not in near]
    return sib_models, [s.split(".")[-1] for s in sib_sources]


def make_distractors(
    incident_id: str, seed: int, graph: LineageGraph, plan: FaultPlan | None,
) -> FaultPlan:
    """Two harmless red herrings per incident (v1.4), packaged as a FaultPlan to apply.

    Kinds: a comment-only SQL edit on a sibling model (plus a model_sql change entry), a
    slow-but-complete extract of a sibling raw table, and an unused dbt var (plus a
    dbt_var change entry). None of them changes any data, test or monitor result.
    """
    rng = np.random.default_rng([seed, 4])
    root = plan.root_cause_component if plan else None
    models, tables = _sibling_candidates(graph, root)
    patched = {p.path for p in (plan.file_patches if plan else [])}
    models = [m for m in models if graph.node(m).path and graph.node(m).path not in patched]
    root_table = root.split(".")[-1] if root and root.startswith(("source.", "task.")) else None
    if root and root.startswith("task."):
        root_table = root.split(".")[-1].removeprefix("extract_")
    tables = [t for t in tables if t != root_table and not any(
        f.table == t for f in (plan.extract_faults if plan else []))]
    kinds = [k for k, ok in (("sql", bool(models)), ("slow", bool(tables)), ("var", True)) if ok]
    chosen = sorted(rng.choice(len(kinds), size=min(2, len(kinds)), replace=False))
    out = FaultPlan(fault_type="schema_drift", root_cause_component="distractors",
                    description="harmless red herrings", reference_fix={})
    for i in chosen:
        kind = kinds[int(i)]
        when = ts(1, int(rng.integers(9, 18)), int(rng.integers(0, 60)))
        cid = "chg-" + hashlib.sha1(f"{incident_id}/{kind}".encode()).hexdigest()[:6]
        author = ["dana@example.com", "lee@example.com", "sam@example.com"][int(rng.integers(0, 3))]
        if kind == "sql":
            m = models[int(rng.integers(0, len(models)))]
            info = graph.node(m)
            msg = _SQL_MESSAGES[int(rng.integers(0, len(_SQL_MESSAGES)))].format(m=info.name)
            out.file_patches.append(FilePatch(path=info.path, find="", replace=f"-- {msg}\n"))
            out.change_entries.append(ChangeEntry(change_id=cid, timestamp=when, author=author,
                                                  message=msg, kind="model_sql", files=[info.path]))
            out.distractors.append(f"comment-only SQL edit on {m}")
        elif kind == "slow":
            t = tables[int(rng.integers(0, len(tables)))]
            out.extract_faults.append(ExtractFault(table=t, mode="slow"))
            out.distractors.append(f"slow but complete extract of raw.{t}")
        else:
            name, value, msg = _VAR_DISTRACTORS[int(rng.integers(0, len(_VAR_DISTRACTORS)))]
            out.var_overrides[name] = value
            out.change_entries.append(ChangeEntry(change_id=cid, timestamp=when, author=author,
                                                  message=msg, kind="dbt_var",
                                                  files=["dbt_project.yml"]))
            out.distractors.append(f"unused dbt var {name}")
    return out


def _combine(plan: FaultPlan | None, extra: FaultPlan | None) -> FaultPlan | None:
    if extra is None:
        return plan
    if plan is None:
        return extra
    return plan.model_copy(update={
        "file_patches": plan.file_patches + extra.file_patches,
        "extract_faults": plan.extract_faults + extra.extract_faults,
        "var_overrides": {**extra.var_overrides, **plan.var_overrides},
    })


# --------------------------------------------------------------------------- one day
def _run_day(
    ws: Workspace, spec: PipelineSpec, run_prefix: str, seed: int, day: int,
    gen: GeneratorState, plan: FaultPlan | None,
    day1_counts: dict[str, float] | None, prev_exposure_ok: dict[str, bool] | None,
) -> _DayOutput:
    date = DAYS[day]
    if plan is not None:
        apply_project_changes(ws.project_dir, plan)
    snapshot_project(ws, day, spec)

    batches = generate_day(spec, date, np.random.default_rng([seed, day]), gen)
    xlog = LogWriter(ws.log_path("extract", day), ts(day, 5))
    con = duckdb.connect(str(ws.warehouse_path))
    try:
        load_day(con, spec, batches, date, xlog,
                 mutations=plan.raw_mutations if plan else None,
                 faults=plan.extract_faults if plan else None,
                 rng=np.random.default_rng([seed, day, 1]))
    finally:
        con.close()
    xlog.save()

    run_results, manifest = run_dbt(ws.project_dir, ws.warehouse_path, date)
    dlog = LogWriter(ws.log_path("dbt", day), ts(day, 6))
    dlog("INFO", "runner", f"dbt build logical_date={date}")
    nodes = node_results(run_results, manifest, dlog, ws.project_dir)
    mons = run_monitors(ws.warehouse_path, spec, manifest, nodes, day,
                        day1_counts, prev_exposure_ok)
    for m in mons:
        dlog("INFO" if m.passed else "WARN", m.node_id,
             f"MONITOR {m.monitor} {'OK' if m.passed else 'FAILED'}: {m.message}")
    dlog.save()
    snapshot_schema(ws, day)

    failed = any(n.status in ("error", "fail") for n in nodes) or not all(m.passed for m in mons)
    run = RunRecord(
        run_id=f"{run_prefix}-day{day}", day=day, logical_date=date,
        started_at=ts(day, 6), finished_at=ts(day, 6, 30),
        status="failed" if failed else "success", nodes=nodes, monitors=mons,
    )
    _write_json(ws.run_path(day), run.model_dump(mode="json"))
    return _DayOutput(run, manifest, dlog.times)


def _row_counts(run: RunRecord) -> dict[str, float]:
    return {m.node_id: m.value for m in run.monitors if m.monitor == "row_count"}


def _exposure_ok(run: RunRecord) -> dict[str, bool]:
    return {m.node_id: m.passed for m in run.monitors if m.node_id.startswith("exposure.")}


# --------------------------------------------------------------------------- public API
def build_workspace(
    spec: IncidentSpec, pipeline_dir: Path, out_root: Path, injector: Injector | None,
) -> BuildResult:
    """Simulate one incident into `out_root/<incident_id>/` (docs/workspace_format.md)."""
    pipeline_dir = Path(pipeline_dir)
    pspec = load_pipeline_spec(pipeline_dir)
    ws = Workspace(Path(out_root).resolve() / spec.incident_id)
    if ws.root.exists():
        shutil.rmtree(ws.root)
    ws.observable.mkdir(parents=True)
    shutil.copytree(pipeline_dir, ws.project_dir, ignore=_IGNORE)
    _write_json(ws.lineage_extras_path, lineage_extras(pspec))

    # Day 1 (healthy), then save the day-1 state for rerun_day2.
    gen = GeneratorState()
    d1 = _run_day(ws, pspec, spec.incident_id, spec.seed, 1, gen, None, None, None)
    _write_json(ws.manifest_path, normalize_manifest(d1.manifest, d1.run.run_id, ws.project_dir),
                indent=None)
    state = ws.root / STATE_DIR
    shutil.copytree(ws.project_dir, state / "project", ignore=_IGNORE)
    shutil.copyfile(ws.warehouse_path, state / "warehouse.duckdb")
    _write_json(state / "state.json", {
        "incident_id": spec.incident_id, "seed": spec.seed,
        "pipeline_spec": pspec.model_dump(mode="json"), "generator": gen.to_dict(),
        "day1_row_counts": _row_counts(d1.run), "day1_exposure_ok": _exposure_ok(d1.run),
    })

    # Fault injection between the runs.
    plan = injector(ws, spec.params, np.random.default_rng(spec.seed)) if injector else None
    graph1 = LineageGraph.from_manifest(ws.manifest_path, ws.lineage_extras_path)
    extra = make_distractors(spec.incident_id, spec.seed, graph1, plan)
    if plan is not None:
        plan = plan.model_copy(update={"distractors": extra.distractors})
    changes = [distractor_change(spec.incident_id, spec.seed, d1.manifest)] + extra.change_entries
    if plan is not None:
        changes += plan.change_entries
    _write_json(state / "distractors.json", extra.model_dump(mode="json"))
    changes.sort(key=lambda c: (c.timestamp, c.change_id))
    ws.changes_path.parent.mkdir(parents=True, exist_ok=True)
    ws.changes_path.write_text("".join(c.model_dump_json() + "\n" for c in changes))

    # Day 2 (incident day).
    d2 = _run_day(ws, pspec, spec.incident_id, spec.seed, 2, gen, _combine(plan, extra),
                  _row_counts(d1.run), _exposure_ok(d1.run))
    _write_json(ws.manifest_path, normalize_manifest(d2.manifest, d2.run.run_id, ws.project_dir),
                indent=None)

    graph = LineageGraph.from_manifest(ws.manifest_path, ws.lineage_extras_path)
    alert = choose_alert(d2.run, graph, plan.alert_node_override if plan else None, d2.node_times)
    if alert is not None:
        ws.alert_path.write_text(alert.model_dump_json(indent=2))
    gold = None
    if plan is not None and alert is not None:
        try:
            gold = make_gold(plan, alert, graph)
        except ValueError:
            gold = None  # alert not downstream of the root; validation reports it
    return BuildResult(workspace=ws, plan=plan, alert=alert, gold=gold)


def rerun_day2(ws: Workspace, plan: FaultPlan | None, scratch: Path) -> RunRecord:
    """Re-run day 2 from the saved day-1 state into `scratch/` (a throwaway workspace)."""
    state_dir = ws.root / STATE_DIR
    state = json.loads((state_dir / "state.json").read_text())
    pspec = PipelineSpec.model_validate(state["pipeline_spec"])
    sws = Workspace(Path(scratch).resolve())
    if sws.root.exists():
        shutil.rmtree(sws.root)
    sws.observable.mkdir(parents=True)
    shutil.copytree(state_dir / "project", sws.project_dir)
    shutil.copyfile(state_dir / "warehouse.duckdb", sws.warehouse_path)
    gen = GeneratorState.from_dict(state["generator"])
    extra = None  # distractors always run, so a clean rerun also proves they are harmless
    if (state_dir / "distractors.json").exists():
        extra = FaultPlan.model_validate_json((state_dir / "distractors.json").read_text())
    out = _run_day(sws, pspec, state["incident_id"], state["seed"], 2, gen, _combine(plan, extra),
                   state["day1_row_counts"], state["day1_exposure_ok"])
    return out.run


def write_incident(spec: IncidentSpec, gold: Gold, incidents_root: Path) -> Path:
    """incidents/<id>/incident.yaml and gold.yaml. Returns the incident directory."""
    d = Path(incidents_root) / spec.incident_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "incident.yaml").write_text(
        yaml.safe_dump(spec.model_dump(mode="json"), sort_keys=False))
    (d / "gold.yaml").write_text(yaml.safe_dump(gold.model_dump(mode="json"), sort_keys=False))
    return d
