from pathlib import Path

import numpy as np
import pytest

from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import IncidentSpec, Workspace
from lineage_lens.sim.injectors import MODES, data_corruption, get_injector, schema_drift
from lineage_lens.sim.runner import build_workspace, rerun_day2

from ...conftest import FIXTURES

ROOT = Path(__file__).resolve().parents[3]
PIPELINES = {
    "toy": FIXTURES / "toy_pipeline",
    "shop": ROOT / "pipelines" / "shop",
    "rides": ROOT / "pipelines" / "rides",
    "saas": ROOT / "pipelines" / "saas",
}
MODULES = {"schema_drift": schema_drift, "data_corruption": data_corruption}
OWN_MODES = [(inj, mode) for (inj, mode) in MODES if inj in MODULES]


def _fake_ws(tmp_path: Path, pipeline: str) -> Workspace:
    ws = Workspace(tmp_path / "ws")
    ws.project_dir.mkdir(parents=True)
    (ws.project_dir / "dbt_project.yml").write_text(f"name: {pipeline}\n")
    return ws


def test_candidates_cover_every_mode_and_pipeline():
    for inj, mode in OWN_MODES:
        for p in PIPELINES:
            assert MODULES[inj].CANDIDATES[p].get(mode), (inj, mode, p)


@pytest.mark.parametrize("inj,mode", OWN_MODES)
def test_plans_are_well_formed(tmp_path, inj, mode):
    for p in PIPELINES:
        ws = _fake_ws(tmp_path / p, p)
        for params in MODULES[inj].CANDIDATES[p][mode]:
            plan = MODULES[inj].inject(ws, {"mode": mode, **params}, np.random.default_rng(0))
            assert plan.fault_type == MODES[(inj, mode)]
            assert plan.change_entries == []
            assert plan.reference_fix["kind"] == "data_patch"
            assert plan.reference_fix["description"] and plan.description
            assert [m.table for m in plan.raw_mutations] == [params["table"]]
            if mode == "dup_batch":
                assert plan.root_cause_component == f"task.{p}.extract_{params['table']}"
            else:
                assert plan.root_cause_component == f"source.{p}.raw.{params['table']}"


def test_unknown_mode_raises(tmp_path):
    ws = _fake_ws(tmp_path, "toy")
    for mod in MODULES.values():
        with pytest.raises(ValueError):
            mod.inject(ws, {"mode": "nope", "table": "orders", "column": "x"},
                       np.random.default_rng(0))


def _first_candidates():
    for inj, mode in OWN_MODES:
        for p in PIPELINES:
            yield pytest.param(inj, mode, p, id=f"{inj}-{mode}-{p}")


@pytest.mark.slow
@pytest.mark.parametrize("inj,mode,pipeline", list(_first_candidates()))
def test_incident_fires_and_fix_clears(tmp_path, inj, mode, pipeline):
    params = {"mode": mode, **MODULES[inj].CANDIDATES[pipeline][mode][0]}
    fault_type = MODES[(inj, mode)]
    spec = IncidentSpec(
        incident_id=f"{pipeline}-{fault_type}-t01", pipeline=pipeline, split="dev",
        fault_type=fault_type, injector=inj, params=params, seed=11,
    )
    res = build_workspace(spec, PIPELINES[pipeline], tmp_path / "ws", get_injector(inj))
    assert res.alert is not None
    assert res.gold is not None, res.alert  # alert is downstream of the root
    assert res.gold.fault_type == fault_type
    assert res.gold.causal_path[-1] == res.alert.failing_node
    graph = LineageGraph.from_manifest(res.workspace.manifest_path,
                                       res.workspace.lineage_extras_path)
    assert graph.is_path(res.gold.causal_path)

    fixed = rerun_day2(res.workspace, None, tmp_path / "scratch")
    assert not [n.node_id for n in fixed.nodes if n.status in ("error", "fail")]
    assert all(m.passed for m in fixed.monitors), [m for m in fixed.monitors if not m.passed]
