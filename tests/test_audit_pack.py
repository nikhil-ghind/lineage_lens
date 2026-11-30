"""scripts/make_audit_pack.py: blinded pack from 3 copies of the toy incident."""

from __future__ import annotations

import csv
import importlib.util
import shutil
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TOY = ROOT / "tests" / "fixtures" / "toy_incident"
TOY_ID = "toy-null_spike-001"


def _load_script():
    spec = importlib.util.spec_from_file_location("make_audit_pack", ROOT / "scripts" / "make_audit_pack.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fake_benchmark(tmp: Path) -> tuple[Path, Path]:
    """3 test-split incidents (different fault classes) built from the toy fixture."""
    incidents, workspaces = tmp / "incidents", tmp / "workspaces"
    for fault in ("null_spike", "schema_drift", "api_timeout"):
        iid = f"toy-{fault}-001"
        spec = yaml.safe_load((TOY / "incident" / "incident.yaml").read_text())
        gold = yaml.safe_load((TOY / "incident" / "gold.yaml").read_text())
        spec.update(incident_id=iid, split="test", fault_type=fault)
        gold["fault_type"] = fault
        (incidents / iid).mkdir(parents=True)
        (incidents / iid / "incident.yaml").write_text(yaml.safe_dump(spec))
        (incidents / iid / "gold.yaml").write_text(yaml.safe_dump(gold))
        obs = workspaces / iid / "observable"
        shutil.copytree(TOY / "workspace" / "observable", obs)
        for p in obs.rglob("*.json"):  # run ids carry the incident id, as in a real build
            p.write_text(p.read_text().replace(TOY_ID, iid))
    (workspaces / "toy-null_spike-001" / "project").mkdir()  # never copied
    return incidents, workspaces


def test_pack_is_blind_and_scores_gold(tmp_path):
    mod = _load_script()
    incidents, workspaces = _fake_benchmark(tmp_path)
    out = tmp_path / "audit"
    rows = mod.build_pack(incidents, workspaces, out, n=3, seed=1)
    assert [b for b, _ in rows] == ["A01", "A02", "A03"]
    assert sorted(i for _, i in rows) == sorted(p.name for p in incidents.iterdir())

    pack = out / "pack"
    observable_files = sorted(
        p.relative_to(TOY / "workspace" / "observable").as_posix()
        for p in (TOY / "workspace" / "observable").rglob("*") if p.is_file())
    forbidden = [i for _, i in rows] + list(mod.FAULT_TYPES)
    for blind_id, _ in rows:
        files = sorted(p.relative_to(pack / blind_id).as_posix()
                       for p in (pack / blind_id).rglob("*") if p.is_file())
        assert files == observable_files  # only observable/, nothing else
        assert mod.find_leaks(pack / blind_id, forbidden) == []
        alert = (pack / blind_id / "alert.json").read_text()
        assert f'"{blind_id}-day2"' in alert
    for p in out.rglob("*"):
        if p.name != "key.csv":
            assert not any(s in p.as_posix().removeprefix(str(tmp_path)) for s in forbidden)

    sheet = list(csv.DictReader((out / "answer_sheet.csv").open()))
    assert [r["blind_id"] for r in sheet] == ["A01", "A02", "A03"]
    assert all(r[k] == "" for r in sheet for k in mod.SHEET_FIELDS[1:])

    key = dict(r for r in csv.reader((out / "key.csv").open()) if r[0] != "blind_id")
    for r in sheet:
        gold = yaml.safe_load((incidents / key[r["blind_id"]] / "gold.yaml").read_text())
        r.update(root_cause_component=gold["root_cause_component"], fault_type=gold["fault_type"],
                 confidence="0.9")
    filled = tmp_path / "filled.csv"
    with filled.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=mod.SHEET_FIELDS)
        w.writeheader()
        w.writerows(sheet)
    assert mod.score_sheet(filled, out / "key.csv", incidents)["joint_accuracy"] == 1.0
    assert mod.score_sheet(out / "answer_sheet.csv", out / "key.csv", incidents)["joint_accuracy"] == 0.0
