"""scripts/build_incidents.py, scripts/validate_incidents.py and sim/cards.py."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from lineage_lens.schemas import Gold, IncidentSpec
from lineage_lens.sim.cards import make_case_card, write_case_cards

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _cli(name: str, *args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(ROOT / "scripts" / f"{name}.py"),
                           *map(str, args)], capture_output=True, text=True, check=False)


build = _load("build_incidents")
validate = _load("validate_incidents")

GOLD = Gold(
    root_cause_component="model.toy.stg_orders", fault_type="config_error",
    causal_path=["model.toy.stg_orders", "model.toy.fct_orders"],
    blast_radius=["model.toy.fct_orders"],
    reference_fix={"kind": "config", "description": "restore the var"},
)


def _spec(split: str) -> IncidentSpec:
    return IncidentSpec(
        incident_id="toy-config_error-001", pipeline="toy", split=split,
        fault_type="config_error", injector="config_fault", params={"mode": "var"}, seed=1,
    )


def _front_matter(text: str) -> tuple[dict, str]:
    assert text.startswith("---\n")
    _, fm, body = text.split("---\n", 2)
    return yaml.safe_load(fm), body.strip()


def test_plan_specs_ids_splits_and_seeds():
    specs = build.plan_specs(["toy", "shop"])
    ids = [s["incident_id"] for s in specs]
    assert len(ids) == len(set(ids))
    assert "toy-config_error-001" in ids and "shop-stale_incremental-002" in ids
    for s in specs:
        assert s["split"] == "dev"
        assert s["seed"] == build.stable_seed(s["incident_id"])
        IncidentSpec.model_validate(s)
    assert build.plan_specs(["rides"])[0]["split"] == "test"
    limited = build.plan_specs(["shop"], limit_per_class=1)
    assert all(s["incident_id"].endswith("-001") for s in limited)
    assert [s["incident_id"] for s in build.plan_specs(["shop"], only=ids[-1])] == [ids[-1]]


def test_case_card_format():
    fm, body = _front_matter(make_case_card(_spec("dev"), GOLD, "valid_order_statuses shrank."))
    assert fm == {"id": "cc-toy-config_error-001", "incident_id": "toy-config_error-001",
                  "pipeline": "toy", "fault_type": "config_error",
                  "root_cause_component": "model.toy.stg_orders"}
    assert 2 <= body.count(". ") + 1 <= 4


def test_case_card_refuses_test_split(tmp_path):
    with pytest.raises(ValueError):
        make_case_card(_spec("test"), GOLD, "x")
    d = tmp_path / "inc" / "toy-config_error-001"
    d.mkdir(parents=True)
    (d / "incident.yaml").write_text(yaml.safe_dump(_spec("test").model_dump(mode="json")))
    (d / "gold.yaml").write_text(yaml.safe_dump(GOLD.model_dump(mode="json")))
    (d / "plan.json").write_text(json.dumps({"description": "x"}))
    assert write_case_cards(tmp_path / "inc", None, tmp_path / "kn") == []
    assert not list((tmp_path / "kn" / "case_cards").iterdir())


@pytest.mark.slow
def test_build_validate_and_cards_on_toy(tmp_path):
    """Runs the real CLIs in subprocesses (so --jobs uses a process pool)."""
    inc, ws, kn = tmp_path / "incidents", tmp_path / "workspaces", tmp_path / "knowledge"
    proc = _cli("build_incidents", "--pipelines", "toy", "--out-incidents", inc,
                "--out-workspaces", ws, "--limit-per-class", "1", "--jobs", "2",
                "--cards", "--knowledge", kn)
    out = proc.stdout
    assert proc.returncode == 0, out + proc.stderr
    ids = sorted(p.name for p in inc.iterdir())
    assert "toy-config_error-001" in ids
    assert all(i.endswith("-001") for i in ids)
    for i in ids:
        assert {"incident.yaml", "gold.yaml", "plan.json"} <= {p.name for p in (inc / i).iterdir()}
    assert "config_error" in out and "TOTAL" in out

    proc = _cli("validate_incidents", "--incidents", inc, "--workspaces", ws, "--jobs", "2")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS toy-config_error-001" in proc.stdout

    card = kn / "case_cards" / "toy-config_error-001.md"
    fm, body = _front_matter(card.read_text())
    assert fm["id"] == "cc-toy-config_error-001" and fm["pipeline"] == "toy"
    assert fm["fault_type"] == "config_error"
    assert fm["root_cause_component"] == "model.toy.stg_orders"
    assert "row-count" in body


@pytest.mark.slow
def test_validate_reports_failure(tmp_path, capsys):
    inc, ws = tmp_path / "incidents", tmp_path / "workspaces"
    assert build.main(["--pipelines", "toy", "--only", "toy-config_error-001",
                       "--out-incidents", str(inc), "--out-workspaces", str(ws)]) == 0
    gold_path = inc / "toy-config_error-001" / "gold.yaml"
    gold = yaml.safe_load(gold_path.read_text())
    gold["causal_path"] = list(reversed(gold["causal_path"]))
    gold_path.write_text(yaml.safe_dump(gold))
    assert validate.main(["--incidents", str(inc), "--workspaces", str(ws)]) == 1
    assert "FAIL toy-config_error-001" in capsys.readouterr().out
