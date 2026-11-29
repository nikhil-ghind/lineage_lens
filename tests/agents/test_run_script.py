"""scripts/run.py on the toy incident with ScriptedLLM (alert_only)."""

from __future__ import annotations

import importlib.util
import json

from lineage_lens.schemas import RunTrace

from ..conftest import FIXTURES, TOY_INCIDENT

ROOT = FIXTURES.parents[1]


def load_run_module():
    spec = importlib.util.spec_from_file_location("run_script", ROOT / "scripts" / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_run_alert_only_on_toy(tmp_path):
    sample = RunTrace.model_validate_json((FIXTURES / "sample_run.json").read_text())
    diag = sample.diagnosis.model_dump(mode="json")
    diag["evidence"], diag["alternatives_ruled_out"] = [], []
    script = tmp_path / "script.json"
    script.write_text(json.dumps([diag]))

    written = load_run_module().main([
        "--config", "alert_only", "--model", "scripted",
        "--incidents", str(TOY_INCIDENT / "incident"),
        "--workspaces", str(TOY_INCIDENT / "workspace"),
        "--out", str(tmp_path / "results"), "--repeats", "2", "--scripted", str(script),
    ])
    expected = tmp_path / "results/ablation_v1/alert_only/scripted"
    assert written == [expected / "toy-null_spike-001__r0.json", expected / "toy-null_spike-001__r1.json"]
    trace = RunTrace.model_validate_json(written[1].read_text())
    assert trace.repeat == 1 and trace.config == "alert_only" and trace.error is None
    assert trace.diagnosis.root_cause_component == "source.toy.raw.orders"
    assert trace.usage.n_llm_calls == 1 and trace.ledger == []
