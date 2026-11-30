"""Few-shot traces (scripts/make_fewshot.py): real evidence ids, closure, shop-only."""

import importlib.util
import re
import sys
from pathlib import Path

import pytest
import yaml

from lineage_lens.agents.common import default_graph_loader
from lineage_lens.agents.critic import check_closure
from lineage_lens.schemas import Workspace

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


make_fewshot = _load("make_fewshot")
run_script = _load("run")


@pytest.fixture(scope="module")
def workspaces(tmp_path_factory) -> Path:
    """Use the local workspaces/ if built; otherwise build the 2 incidents (deterministic)."""
    local = ROOT / "workspaces"
    if all((local / i / "observable").is_dir() for i in make_fewshot.TRACES):
        return local
    build = _load("build_incidents")
    out = tmp_path_factory.mktemp("fewshot")
    for incident_id in make_fewshot.TRACES:
        (spec,) = build.plan_specs(["shop"], only=incident_id)
        res = build.build_one(spec, str(out / "incidents"), str(out / "workspaces"))
        assert res["ok"], res["error"]
    return out / "workspaces"


def test_only_shop_dev_traces_are_loaded():
    shots = run_script.load_fewshot()
    files = sorted(make_fewshot.FEWSHOT_DIR.glob("*.md"))
    assert len(shots) == 2 and [p.stem for p in files] == sorted(make_fewshot.TRACES)
    for incident_id in make_fewshot.TRACES:
        meta = yaml.safe_load((ROOT / "incidents" / incident_id / "incident.yaml").read_text())
        assert meta["pipeline"] == "shop" and meta["split"] == "dev"
    faults = {make_fewshot.load_gold(i).fault_type for i in make_fewshot.TRACES}
    assert len(faults) == 2


@pytest.mark.parametrize("incident_id", sorted(make_fewshot.TRACES))
def test_trace_passes_closure_with_real_evidence(incident_id, workspaces):
    text, ledger, diagnosis, alert = make_fewshot.build_trace(incident_id, workspaces)
    graph = default_graph_loader(Workspace(workspaces / incident_id))
    report = check_closure(diagnosis, ledger, graph, alert)
    assert report.passed, report.missing
    # the committed file is exactly what the real tool calls produce
    committed = (make_fewshot.FEWSHOT_DIR / f"{incident_id}.md").read_text()
    assert committed == text
    ids = {r.evidence_id for r in ledger}
    assert set(re.findall(r"ev_[0-9a-f]{10}", committed)) == ids
