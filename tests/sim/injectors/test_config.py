"""config_fault injector: stale_incremental (watermark) and config_error (var)."""

import shutil
from pathlib import Path

import numpy as np
import pytest

from lineage_lens.schemas import IncidentSpec, Workspace
from lineage_lens.sim.injectors import MODES, candidates
from lineage_lens.sim.injectors import config_fault as cf
from lineage_lens.sim.runner import build_workspace
from lineage_lens.sim.validate import validate_incident

ROOT = Path(__file__).resolve().parents[3]
PIPELINES = {
    "toy": ROOT / "tests" / "fixtures" / "toy_pipeline",
    "shop": ROOT / "pipelines" / "shop",
    "rides": ROOT / "pipelines" / "rides",
    "saas": ROOT / "pipelines" / "saas",
}
FIRST = [(p, m) for p in PIPELINES for m in ("watermark", "var") if m in cf.CANDIDATES[p]]


def _fake_ws(tmp_path: Path, pipeline: str) -> Workspace:
    ws = Workspace(tmp_path / "ws")
    ws.project_dir.mkdir(parents=True)
    shutil.copyfile(PIPELINES[pipeline] / "dbt_project.yml", ws.project_dir / "dbt_project.yml")
    return ws


def test_candidates_shape():
    for p in ("shop", "rides", "saas"):
        assert set(cf.CANDIDATES[p]) == {"watermark", "var"}
        for plist in cf.CANDIDATES[p].values():
            assert 2 <= len(plist) <= 3
    got = [c for c in candidates("shop") if c[0] == "config_fault"]
    assert {ft for _, _, ft in got} == {"stale_incremental", "config_error"}


@pytest.mark.parametrize("pipeline", list(PIPELINES))
def test_plans_are_well_formed(tmp_path, pipeline):
    ws = _fake_ws(tmp_path, pipeline)
    for mode, plist in cf.CANDIDATES[pipeline].items():
        for params in plist:
            plan = cf.inject(ws, {"mode": mode, **params}, np.random.default_rng(1))
            assert plan.fault_type == MODES[("config_fault", mode)]
            assert plan.root_cause_component == f"model.{pipeline}.{params['model']}"
            assert plan.var_overrides and plan.reference_fix["kind"] == "config"
            (chg,) = plan.change_entries
            assert chg.kind == "dbt_var" and chg.files == ["dbt_project.yml"]
            assert chg.timestamp.isoformat()[:10] == "2026-03-01"
            assert 9 <= chg.timestamp.hour < 18


def test_unknown_var_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        cf.inject(_fake_ws(tmp_path, "shop"),
                  {"mode": "var", "model": "stg_orders", "var": "nope", "value": []},
                  np.random.default_rng(0))


@pytest.mark.slow
@pytest.mark.parametrize("pipeline,mode", FIRST)
def test_alert_fires_and_fix_clears(tmp_path, pipeline, mode):
    params = {"mode": mode, **cf.CANDIDATES[pipeline][mode][0]}
    fault_type = MODES[("config_fault", mode)]
    spec = IncidentSpec(
        incident_id=f"{pipeline}-{fault_type}-001", pipeline=pipeline,
        split="dev" if pipeline in ("toy", "shop") else "test", fault_type=fault_type,
        injector="config_fault", params=params, seed=11,
    )
    res = build_workspace(spec, PIPELINES[pipeline], tmp_path / "ws", cf.inject)
    assert res.alert is not None
    assert res.alert.signal == "row_count"
    assert res.gold is not None and res.gold.fault_type == fault_type
    assert res.gold.root_cause_component == f"model.{pipeline}.{params['model']}"
    if mode == "watermark":
        assert res.alert.failing_node == res.gold.root_cause_component

    # validate_incident re-runs day 2 without the plan (the fix) and checks it is clean.
    rep = validate_incident(spec, res.workspace, res.gold, PIPELINES[pipeline],
                            scratch=tmp_path / "scratch")
    assert rep.passed, rep.messages
