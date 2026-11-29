import shutil
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from lineage_lens.schemas import IncidentSpec, Workspace
from lineage_lens.sim.injectors import MODES, candidates, extract_fault, get_injector, model_edit
from lineage_lens.sim.runner import apply_project_changes, build_workspace, rerun_day2

from ...conftest import FIXTURES

REPO = Path(__file__).resolve().parents[3]
PIPELINES = {
    "toy": FIXTURES / "toy_pipeline",
    "shop": REPO / "pipelines" / "shop",
    "rides": REPO / "pipelines" / "rides",
    "saas": REPO / "pipelines" / "saas",
}
OURS = {"model_edit": model_edit, "extract_fault": extract_fault}


def _all_candidates():
    for name, mod in OURS.items():
        for pipe, modes in mod.CANDIDATES.items():
            for mode, plist in modes.items():
                for i, params in enumerate(plist):
                    yield name, pipe, mode, i, params


def _ws(tmp_path: Path, pipe: str) -> Workspace:
    ws = Workspace(tmp_path / pipe)
    shutil.copytree(PIPELINES[pipe], ws.project_dir,
                    ignore=shutil.ignore_patterns("target", "logs", "dbt_packages"))
    return ws


# --------------------------------------------------------------------------- fast checks
def test_candidates_cover_all_pipelines_and_modes():
    for name, mod in OURS.items():
        assert set(mod.CANDIDATES) == set(PIPELINES)
        for modes in mod.CANDIDATES.values():
            assert {m for (n, m) in MODES if n == name} >= set(modes)
            for plist in modes.values():
                assert 1 <= len(plist) <= 3
                assert len({str(sorted(p.items())) for p in plist}) == len(plist)  # distinct
    assert "join_type" not in model_edit.CANDIDATES["saas"]  # none valid there (see module)
    # Registry enumerates them with "mode" added.
    assert any(n == "model_edit" for n, _, _ in candidates("shop"))


@pytest.mark.parametrize("name,pipe,mode,i,params", list(_all_candidates()))
def test_plan_is_well_formed(tmp_path, name, pipe, mode, i, params):
    ws = _ws(tmp_path, pipe)
    rng = np.random.default_rng(3)
    plan = OURS[name].inject(ws, {"mode": mode, **params}, rng)
    assert plan.fault_type == MODES[(name, mode)]
    assert plan.description and plan.reference_fix["kind"] in ("file_patch", "data_patch")
    if name == "extract_fault":
        assert plan.root_cause_component == f"task.{pipe}.extract_{params['table']}"
        assert not plan.change_entries and not plan.file_patches
        assert [f.mode for f in plan.extract_faults] == [mode]
        return
    # model_edit: one patch that applies, one change entry inside the working day.
    assert plan.root_cause_component == f"model.{pipe}.{params['model']}"
    (patch,), (change,) = plan.file_patches, plan.change_entries
    assert change.kind == "model_sql" and change.files == [patch.path]
    assert "bug" not in change.message.lower() and "break" not in change.message.lower()
    lo = datetime(2026, 3, 1, 9, tzinfo=UTC)
    assert lo <= change.timestamp <= datetime(2026, 3, 1, 18, tzinfo=UTC)
    before = (ws.project_dir / patch.path).read_text()
    apply_project_changes(ws.project_dir, plan)
    after = (ws.project_dir / patch.path).read_text()
    assert after != before
    fix = plan.reference_fix
    assert after.replace(fix["find"], fix["replace"]) == before
    if mode == "join_type":
        assert "inner join" in after
    else:
        assert plan.alert_node_override == f"exposure.{pipe}.{params['exposure']}"


def test_inject_is_deterministic(tmp_path):
    ws = _ws(tmp_path, "shop")
    params = {"mode": "join_type", **model_edit.CANDIDATES["shop"]["join_type"][0]}
    a = model_edit.inject(ws, params, np.random.default_rng(5))
    b = model_edit.inject(ws, params, np.random.default_rng(5))
    assert a == b


def test_bad_params_raise(tmp_path):
    ws = _ws(tmp_path, "shop")
    rng = np.random.default_rng(0)
    with pytest.raises(ValueError):
        model_edit.inject(ws, {"mode": "join_type", "model": "fct_orders",
                               "join": "left join nowhere"}, rng)
    with pytest.raises(ValueError):
        extract_fault.inject(ws, {"mode": "timeout", "table": "orders"}, rng)
    with pytest.raises(ValueError):
        model_edit.inject(ws, {"mode": "nope"}, rng)


# --------------------------------------------------------------------------- dbt runs
def _first_per_mode_and_pipeline():
    seen = set()
    for name, pipe, mode, _, params in _all_candidates():
        if (name, pipe, mode) not in seen:
            seen.add((name, pipe, mode))
            yield pytest.param(name, pipe, mode, params, id=f"{name}-{mode}-{pipe}")


@pytest.mark.slow
@pytest.mark.parametrize("name,pipe,mode,params", list(_first_per_mode_and_pipeline()))
def test_incident_alerts_and_fix_clears(tmp_path, name, pipe, mode, params):
    fault_type = MODES[(name, mode)]
    spec = IncidentSpec(
        incident_id=f"{pipe}-{fault_type}-001", pipeline=pipe, split="dev",
        fault_type=fault_type, injector=name, params={"mode": mode, **params}, seed=11,
    )
    res = build_workspace(spec, PIPELINES[pipe], tmp_path / "ws", get_injector(name))
    assert res.alert is not None
    assert res.gold is not None, "alert is not downstream of the root cause"
    assert res.gold.fault_type == fault_type
    assert res.gold.root_cause_component == res.plan.root_cause_component
    if mode == "break_upstream":
        assert res.alert.failing_node == res.plan.alert_node_override
        assert res.alert.signal == "freshness"
    if mode == "join_type":
        assert res.alert.signal == "row_count"

    fixed = rerun_day2(res.workspace, None, tmp_path / "scratch")
    assert not [n.node_id for n in fixed.nodes if n.status in ("error", "fail")]
    assert all(m.passed for m in fixed.monitors)
