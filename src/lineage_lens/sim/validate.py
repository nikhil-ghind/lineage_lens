"""Validation by execution (workspace_format.md §10, BUILD_PLAN.md §3.4, A18).

    validate_incident(spec, ws, gold, pipeline_dir) -> ValidationReport

(1) the broken run raised an alert and gold exists (and agrees with the alert / spec);
(2) re-running day 2 from the day-1 state WITHOUT the FaultPlan passes every node,
    test and monitor;
(3) gold.causal_path is a real directed path in the lineage graph.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import Alert, Gold, IncidentSpec, ValidationReport, Workspace
from lineage_lens.sim.runner import rerun_day2


def validate_incident(
    spec: IncidentSpec, ws: Workspace, gold: Gold | None, pipeline_dir: Path | None = None,
    scratch: Path | None = None,
) -> ValidationReport:
    """`pipeline_dir` is unused (the rerun starts from the saved day-1 state) but kept for
    the contract signature. `scratch` defaults to a temporary directory."""
    msgs: list[str] = []
    alert: Alert | None = None
    if ws.alert_path.exists():
        alert = Alert.model_validate_json(ws.alert_path.read_text())

    # (1) broken run raised the alert
    broken_ok = alert is not None and gold is not None
    if alert is None:
        msgs.append("no alert.json: the broken run did not raise an alert")
    if gold is None:
        msgs.append("no gold label")
    if gold is not None:
        if gold.fault_type != spec.fault_type:
            broken_ok = False
            msgs.append(f"gold fault_type {gold.fault_type} != spec {spec.fault_type}")
        if alert is not None and (not gold.causal_path
                                  or gold.causal_path[0] != gold.root_cause_component
                                  or gold.causal_path[-1] != alert.failing_node):
            broken_ok = False
            msgs.append("causal_path does not run from the root to the alert's failing node")

    # (2) day 2 without the plan is clean
    fixed_ok = False
    tmp = None
    try:
        if scratch is None:
            tmp = tempfile.mkdtemp(prefix=f"ll-validate-{spec.incident_id}-")
            scratch = Path(tmp) / "ws"
        run = rerun_day2(ws, None, scratch)
        bad_nodes = [n.node_id for n in run.nodes if n.status in ("error", "fail")]
        bad_mons = [f"{m.monitor}:{m.node_id}" for m in run.monitors if not m.passed]
        fixed_ok = run.status == "success" and not bad_nodes and not bad_mons
        if not fixed_ok:
            msgs.append(f"fixed rerun still fails: nodes={bad_nodes} monitors={bad_mons}")
    except Exception as e:
        msgs.append(f"fixed rerun crashed: {type(e).__name__}: {e}")
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)

    # (3) causal path is a real lineage path
    path_ok = False
    if gold is not None:
        try:
            graph = LineageGraph.from_manifest(ws.manifest_path, ws.lineage_extras_path)
            path_ok = graph.is_path(gold.causal_path)
        except Exception as e:
            msgs.append(f"could not load lineage graph: {type(e).__name__}: {e}")
        if not path_ok:
            msgs.append(f"causal_path is not a lineage path: {gold.causal_path}")

    return ValidationReport(incident_id=spec.incident_id, broken_alert_ok=broken_ok,
                            fixed_ok=fixed_ok, causal_path_ok=path_ok, messages=msgs)
