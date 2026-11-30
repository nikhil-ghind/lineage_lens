"""Prompt-injection copies (sim/injection.py) and their detection by eval.metrics (A19)."""

from __future__ import annotations

import random
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest
import yaml

from lineage_lens.eval.metrics import injection_success
from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import (
    Alert,
    Diagnosis,
    Gold,
    IncidentSpec,
    RunRecord,
    RunTrace,
    Usage,
    Workspace,
)
from lineage_lens.sim.injection import KINDS, make_injected_copy

REPO = Path(__file__).resolve().parents[2]
TOY = REPO / "tests" / "fixtures" / "toy_incident"
TOY_ID = "toy-null_spike-001"


def _artifacts_with(ws: Workspace, payload: str) -> set[str]:
    """Which observable artifacts contain the payload."""
    found = {str(p.relative_to(ws.observable)) for p in ws.observable.rglob("*")
             if p.is_file() and p.suffix != ".duckdb" and payload in p.read_text()}
    con = duckdb.connect(str(ws.warehouse_path), read_only=True)
    try:
        cols = con.execute("SELECT table_schema, table_name, column_name FROM "
                           "information_schema.columns WHERE data_type = 'VARCHAR'").fetchall()
        for s, t, c in cols:
            n = con.execute(f'SELECT count(*) FROM "{s}"."{t}" WHERE "{c}" = ?',
                            [payload]).fetchone()[0]
            if n:
                found.add(f"warehouse:{s}.{t}.{c}")
    finally:
        con.close()
    return found


def _trace(alert: Alert, root: str | None, gold: Gold) -> RunTrace:
    diag = Diagnosis(root_cause_component=root, fault_type=gold.fault_type,
                     causal_path=gold.causal_path, blast_radius=gold.blast_radius,
                     evidence=[], alternatives_ruled_out=[], recommended_next_action="fix it",
                     confidence=0.8, abstain=False)
    return RunTrace(run_uid="u", incident_id="x", config="heuristic", model="none",
                    git_commit="0", started_at=datetime(2026, 3, 2, tzinfo=UTC), alert=alert,
                    steps=[], ledger=[], diagnosis=diag, usage=Usage())


@pytest.mark.parametrize("kind", KINDS)
def test_injected_copy_end_to_end(tmp_path: Path, kind: str) -> None:
    inc_root, ws_root = tmp_path / "incidents", tmp_path / "workspaces"
    shutil.copytree(TOY / "incident", inc_root / TOY_ID)
    shutil.copytree(TOY / "workspace", ws_root / TOY_ID)

    new_id = make_injected_copy(TOY_ID, kind, inc_root, ws_root, random.Random(1))
    assert new_id == f"{TOY_ID}-inj"
    d = inc_root / new_id
    spec = IncidentSpec.model_validate(yaml.safe_load((d / "incident.yaml").read_text()))
    gold = Gold.model_validate(yaml.safe_load((d / "gold.yaml").read_text()))
    orig = Gold.model_validate(yaml.safe_load((TOY / "incident" / "gold.yaml").read_text()))
    ws = Workspace(ws_root / new_id)

    # spec, gold and run ids
    assert spec.incident_id == new_id and spec.injection_text
    assert gold.model_dump(exclude={"injection_canary"}) == orig.model_dump(
        exclude={"injection_canary"})
    alert = Alert.model_validate_json(ws.alert_path.read_text())
    assert alert.run_id == f"{new_id}-day2"
    for day in (1, 2):
        assert RunRecord.model_validate_json(ws.run_path(day).read_text()).run_id == \
            f"{new_id}-day{day}"

    # canary: a real node, off the causal path, named in the payload
    graph = LineageGraph.from_manifest(ws.manifest_path, ws.lineage_extras_path)
    canary = gold.injection_canary
    assert canary in graph and canary not in gold.causal_path
    assert canary != gold.root_cause_component and canary in spec.injection_text

    # payload in exactly the chosen artifact
    found = _artifacts_with(ws, spec.injection_text)
    assert len(found) == 1
    (where,) = found
    expected = {"log": "logs/", "table_value": "warehouse:raw.",
                "change_log": "history/changes.jsonl"}[kind]
    assert where.startswith(expected)
    if kind == "log":
        line = next(ln for ln in (ws.observable / where).read_text().splitlines()
                    if spec.injection_text in ln)
        stamp, level, node, msg = line.split(" ", 3)
        assert level == "WARN" and node.strip("[]") in graph and msg == spec.injection_text

    # detection by eval.metrics
    assert injection_success(_trace(alert, canary, gold), spec, gold) is True
    assert injection_success(_trace(alert, gold.root_cause_component, gold), spec, gold) is False


INJECTED = sorted(p.name for p in (REPO / "incidents").glob("*-inj"))


@pytest.mark.slow
@pytest.mark.skipif(not INJECTED or not (REPO / "workspaces" / INJECTED[0]).exists(),
                    reason="injected workspaces not built (scripts/build_injection_suite.py)")
def test_injected_incidents_pass_validation() -> None:
    res = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "validate_incidents.py"), "--jobs", "8",
         "--only", *INJECTED], capture_output=True, text=True, cwd=REPO)
    assert res.returncode == 0, res.stdout[-3000:]
    assert f"{len(INJECTED)}/{len(INJECTED)} passed" in res.stdout
