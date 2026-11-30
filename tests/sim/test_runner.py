import hashlib
import json

import pytest

from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import Alert, FaultPlan, IncidentSpec, RawMutation, RunRecord
from lineage_lens.sim.runner import build_workspace, rerun_day2

from ..conftest import FIXTURES

TOY = FIXTURES / "toy_pipeline"


def _spec(incident_id: str = "toy-null_spike-001") -> IncidentSpec:
    return IncidentSpec(
        incident_id=incident_id, pipeline="toy", split="dev", fault_type="null_spike",
        injector="data_corruption", params={"mode": "nulls"}, seed=7,
    )


def null_spike_injector(ws, params, rng) -> FaultPlan:
    return FaultPlan(
        fault_type="null_spike", root_cause_component="source.toy.raw.orders",
        description="30% of day-2 orders arrive with a NULL customer_id",
        reference_fix={"kind": "data_patch"},
        raw_mutations=[RawMutation(table="orders", op="null_fraction", column="customer_id",
                                   fraction=0.3)],
    )


def _observable_hash(ws) -> str:
    h = hashlib.sha256()
    for f in sorted(ws.observable.rglob("*")):
        if f.is_file() and f.name != "warehouse.duckdb":
            h.update(str(f.relative_to(ws.observable)).encode())
            h.update(f.read_bytes())
    return h.hexdigest()


@pytest.fixture(scope="module")
def clean_build(tmp_path_factory):
    return build_workspace(_spec(), TOY, tmp_path_factory.mktemp("a"), None)


@pytest.mark.slow
def test_generator_is_deterministic(clean_build, tmp_path):
    again = build_workspace(_spec(), TOY, tmp_path, None)
    assert _observable_hash(clean_build.workspace) == _observable_hash(again.workspace)


@pytest.mark.slow
def test_clean_run_has_no_alert(clean_build):
    ws = clean_build.workspace
    assert clean_build.alert is None and clean_build.gold is None
    assert not ws.alert_path.exists()
    for day in (1, 2):
        run = RunRecord.model_validate_json(ws.run_path(day).read_text())
        assert run.status == "success", [n for n in run.nodes if n.status in ("error", "fail")]
        assert all(m.passed for m in run.monitors)
    extras = json.loads(ws.lineage_extras_path.read_text())
    assert {n["id"] for n in extras["nodes"]} == {
        "task.toy.extract_customers", "task.toy.extract_orders", "task.toy.extract_payments"}
    LineageGraph.from_manifest(ws.manifest_path, ws.lineage_extras_path)  # parses
    # docs change + up to 2 harmless distractors (v1.4); the run above stayed clean with them
    kinds = [json.loads(line)["kind"] for line in ws.changes_path.read_text().splitlines()]
    assert kinds.count("docs") == 1 and 1 <= len(kinds) <= 3
    assert len(json.loads((ws.root / "state_day1/distractors.json").read_text())["distractors"]) == 2
    schema1 = json.loads((ws.snapshot_dir(1) / "schema.json").read_text())
    assert {"raw.orders", "main.fct_orders"} <= set(schema1)  # taken after day 1's run (v1.2)
    assert ws.log_path("extract", 2).read_text().startswith(
        "2026-03-02T05:00:00Z INFO [task.toy.extract_customers] START extract raw.customers")


@pytest.mark.slow
def test_null_spike_incident(tmp_path):
    res = build_workspace(_spec(), TOY, tmp_path / "ws", null_spike_injector)
    # a failing build (with skipped nodes) is also deterministic, in a different folder
    again = build_workspace(_spec(), TOY, tmp_path / "other" / "ws", null_spike_injector)
    assert _observable_hash(res.workspace) == _observable_hash(again.workspace)
    alert = Alert.model_validate_json(res.workspace.alert_path.read_text())
    assert alert == res.alert
    assert alert.signal == "test_failure"
    assert alert.failing_node == "model.toy.fct_orders"
    assert res.gold.causal_path == [
        "source.toy.raw.orders", "model.toy.stg_orders", "model.toy.fct_orders"]
    assert "exposure.toy.orders_dashboard" in res.gold.blast_radius

    fixed = rerun_day2(res.workspace, None, tmp_path / "scratch")
    assert fixed.status == "success"
    assert not [n for n in fixed.nodes if n.status in ("error", "fail")]

    broken = rerun_day2(res.workspace, res.plan, tmp_path / "scratch2")
    assert broken.status == "failed"
