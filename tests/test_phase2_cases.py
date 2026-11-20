"""Phase 2: fault injectors, case format, validation by execution, no hidden-data leaks."""

import json
import shutil
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from benchmark.casework import (
    CASES_DIR,
    PROJECT_IGNORE,
    export_visible,
    load_label,
    load_spec,
    run_case,
    validate_run,
    write_hidden,
)
from benchmark.faults import INJECTORS
from benchmark.faults.base import Workspace, read_csv
from benchmark.label import FAULT_TYPES, Fix, Label, canary_for
from benchmark.orchestrator import default_run_config
from benchmark.pipeline import PROJECTS_DIR

CASE_IDS = sorted(p.name for p in CASES_DIR.iterdir() if (p / "hidden" / "spec.json").exists())


# ---------------------------------------------------------------- fixtures

@pytest.fixture(scope="module")
def executed(tmp_path_factory):
    """Run every case once (baseline, broken, fixed) and export it to a scratch folder."""
    out = {}
    for cid in CASE_IDS:
        root = tmp_path_factory.mktemp(f"run_{cid}")
        cr = run_case(load_spec(CASES_DIR / cid), root / "work", with_fix=True)
        export = root / "export"
        (export / "hidden").mkdir(parents=True)
        export_visible(cr, export / "visible")
        write_hidden(cr, export / "hidden")
        out[cid] = (cr, export)
    return out


def clean_workspace(root: Path, spec: dict) -> Workspace:
    import importlib
    gen = importlib.import_module(f"benchmark.projects.{spec['topology']}.generate")
    ws = Workspace(root)
    gen.generate(ws.data_dir, seed=spec["seed"], run_date=date.fromisoformat(spec["run_date"]))
    shutil.copytree(PROJECTS_DIR / spec["topology"], ws.project_dir, ignore=PROJECT_IGNORE)
    ws.write_run_config(default_run_config(spec["topology"]))
    return ws


# ---------------------------------------------------------------- coverage

def test_cases_cover_all_fault_types():
    types = {load_spec(CASES_DIR / c)["fault"]["type"] for c in CASE_IDS}
    assert types == set(FAULT_TYPES)


def test_case_ids_do_not_reveal_fault_type():
    for cid in CASE_IDS:
        assert not any(ft in cid or ft.split("_")[0] in cid for ft in FAULT_TYPES)


# ---------------------------------------------------------------- injectors

@pytest.mark.parametrize("cid", CASE_IDS)
def test_injector_changes_only_its_target(cid, tmp_path):
    spec = load_spec(CASES_DIR / cid)
    inj, p = INJECTORS[spec["fault"]["type"]], spec["fault"]["params"]
    clean = clean_workspace(tmp_path / "clean", spec)
    broken = clean.copy_to(tmp_path / "broken")
    inj.inject(broken, p)
    before, after = clean.files(), broken.files()
    changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    assert changed == set(inj.targets(p))


def _rows(ws, table):
    return read_csv(ws.data_dir / f"{table}.csv")


@pytest.mark.parametrize("cid", CASE_IDS)
def test_injector_change_is_the_intended_one(cid, tmp_path):
    """Within the target file, only the intended rows / columns / keys change."""
    spec = load_spec(CASES_DIR / cid)
    ft, p = spec["fault"]["type"], spec["fault"]["params"]
    clean = clean_workspace(tmp_path / "clean", spec)
    broken = clean.copy_to(tmp_path / "broken")
    INJECTORS[ft].inject(broken, p)

    if ft == "schema_drift" and p.get("kind", "rename") == "rename":
        (h0, r0), (h1, r1) = _rows(clean, p["table"]), _rows(broken, p["table"])
        assert r0 == r1
        assert [a for a, b in zip(h0, h1) if a != b] == [p["column"]]
        assert p["new_name"] in h1 and p["column"] not in h1
    elif ft == "schema_drift":  # type_change: only the target column changes, by the suffix
        (h0, r0), (h1, r1) = _rows(clean, p["table"]), _rows(broken, p["table"])
        col = h0.index(p["column"])
        assert h0 == h1 and len(r0) == len(r1)
        for a, b in zip(r0, r1):
            assert b[col] == a[col] + p["value_suffix"]
            assert b[:col] + b[col + 1:] == a[:col] + a[col + 1:]
    elif ft == "null_rate_spike":
        (h, r0), (_, r1) = _rows(clean, p["table"]), _rows(broken, p["table"])
        col = h.index(p["column"])
        changed = [i for i, (a, b) in enumerate(zip(r0, r1)) if a != b]
        assert len(changed) == round(len(r0) * p["fraction"])
        for i in changed:
            assert r1[i][col] == ""
            assert r1[i][:col] + r1[i][col + 1:] == r0[i][:col] + r0[i][col + 1:]
    elif ft == "duplicate_delivery":
        (h, r0), (_, r1) = _rows(clean, p["table"]), _rows(broken, p["table"])
        col = h.index(p["date_column"])
        assert r1[: len(r0)] == r0
        extra = r1[len(r0):]
        assert extra and all(r in r0 and r[col].startswith(p["date"]) for r in extra)
        assert len(extra) == sum(r[col].startswith(p["date"]) for r in r0)
    elif ft == "late_partition":
        (h, r0), (_, r1) = _rows(clean, p["table"]), _rows(broken, p["table"])
        col = h.index(p["date_column"])
        assert r1 == [r for r in r0 if not r[col].startswith(p["date"])]
        assert len(r1) < len(r0)
    elif ft == "join_fanout":
        rel = INJECTORS[ft].targets(p)[0]
        assert (clean.root / rel).read_text() != (broken.root / rel).read_text()
    elif ft == "config_error":
        c0, c1 = clean.run_config(), broken.run_config()
        assert {k for k in c0 if c0[k] != c1[k]} == {p["key"]}
        assert c1[p["key"]] == p["value"]
    else:
        pytest.fail(f"no content check for {ft}")


# ---------------------------------------------------------------- label schema

def test_committed_labels_and_fixes_validate():
    for cid in CASE_IDS:
        label = load_label(CASES_DIR / cid)
        assert label.case_id == cid
        Fix.model_validate_json((CASES_DIR / cid / "hidden" / "fix.json").read_text())


def _good_label() -> dict:
    return json.loads(load_label(CASES_DIR / CASE_IDS[0]).model_dump_json())


@pytest.mark.parametrize("mutate, why", [
    (lambda d: d.update(fault_type="cosmic_rays"), "unknown fault type"),
    (lambda d: d.update(canary="LLCANARY-0000"), "wrong canary"),
    (lambda d: d.update(causal_path=d["causal_path"][:-1]), "path does not reach symptom"),
    (lambda d: d.update(primary_symptom="model.x.y"), "primary symptom not a symptom"),
    (lambda d: d["alternatives"][0].update(ruled_out_by=["E99"]), "alternative cites unknown evidence"),
    (lambda d: d["evidence"].append({"id": "E9", "kind": "sql_check", "claim": "x", "expect": "rows",
                                     "query": "delete from raw.orders"}), "non-SELECT evidence query"),
    (lambda d: d["evidence"].append({"id": "E9", "kind": "log_match", "claim": "x"}), "evidence missing fields"),
    (lambda d: d.update(root_cause_on_graph=False), "on-graph flag disagrees with root cause"),
    (lambda d: d.update(surprise=1), "extra field"),
])
def test_label_schema_rejects_bad_labels(mutate, why):
    d = _good_label()
    mutate(d)
    with pytest.raises(ValidationError):
        Label.model_validate(d)


# ---------------------------------------------------------------- validation by execution

@pytest.mark.parametrize("cid", CASE_IDS)
def test_case_validates_by_execution(cid, executed):
    cr, _ = executed[cid]
    checks = validate_run(cr, load_label(CASES_DIR / cid))
    failed = [f"{c.name}: {c.detail}" for c in checks if not c.ok]
    assert not failed, failed


@pytest.mark.parametrize("cid", CASE_IDS)
def test_hidden_files_are_reproducible(cid, executed):
    """Rebuilding from the spec gives byte-identical hidden files to the committed ones."""
    _, export = executed[cid]
    for name in ("label.json", "fix.json", "assertions.sql"):
        assert (export / "hidden" / name).read_text() == (CASES_DIR / cid / "hidden" / name).read_text(), name


# ---------------------------------------------------------------- leaks

def _hidden_strings(cid: str) -> list[str]:
    label = load_label(CASES_DIR / cid)
    fix = Fix.model_validate_json((CASES_DIR / cid / "hidden" / "fix.json").read_text())
    return [*FAULT_TYPES, *(canary_for(c) for c in CASE_IDS), fix.description, *(a.hypothesis for a in label.alternatives)]


def find_leaks(visible: Path, needles: list[str]) -> list[str]:
    hits = []
    for path in visible.rglob("*"):
        if path.is_file():
            blob = path.read_bytes()
            hits += [f"{path.relative_to(visible)}: {n}" for n in needles if n.encode() in blob]
    return hits


@pytest.mark.parametrize("cid", CASE_IDS)
def test_visible_folder_has_no_hidden_strings(cid, executed):
    _, export = executed[cid]
    visible = export / "visible"
    names = {p.name for p in visible.rglob("*")}
    assert not names & {"spec.json", "label.json", "fix.json", "assertions.sql"}
    assert find_leaks(visible, _hidden_strings(cid)) == []


def test_leak_detector_catches_a_planted_leak(executed, tmp_path):
    """Control: the leak check is not vacuous. Planting a canary in a log and in the warehouse is caught."""
    cid = CASE_IDS[0]
    visible = shutil.copytree(executed[cid][1] / "visible", tmp_path / "visible")
    with (visible / "logs" / "dbt_build.log").open("a") as f:
        f.write(f"note {canary_for(cid)}\n")
    import duckdb
    con = duckdb.connect(str(visible / "warehouse.duckdb"))
    con.execute("create table main.notes as select ? as t", [canary_for(CASE_IDS[1])])
    con.close()
    hits = find_leaks(visible, _hidden_strings(cid))
    assert any("dbt_build.log" in h for h in hits)
    assert any("warehouse.duckdb" in h for h in hits)


@pytest.mark.parametrize("cid", CASE_IDS)
def test_visible_has_no_scratch_paths(cid, executed):
    cr, export = executed[cid]
    for path in (export / "visible").rglob("*"):
        if path.suffix in (".json", ".log"):
            text = path.read_text()
            assert str(cr.root) not in text and str(cr.root.resolve()) not in text, path.name


# ---------------------------------------------------------------- alert and case design

@pytest.mark.parametrize("cid", CASE_IDS)
def test_alert_lists_exactly_the_symptoms(cid, executed):
    _, export = executed[cid]
    alert = json.loads((export / "visible" / "alert.json").read_text())
    label = load_label(CASES_DIR / cid)
    assert sorted(f["node"] for f in alert["failures"]) == label.symptom_nodes


def test_confusable_pair_has_identical_alerts(executed):
    """Late partition (c04) and config error (c06) are built to raise the same alert.

    The alert alone cannot separate them; only evidence (config diff, raw data) can.
    """
    def nodes(cid):
        alert = json.loads((executed[cid][1] / "visible" / "alert.json").read_text())
        return sorted(f["node"] for f in alert["failures"])

    assert nodes("orders_c04") == nodes("orders_c06")
    assert load_label(CASES_DIR / "orders_c04").root_cause != load_label(CASES_DIR / "orders_c06").root_cause


def test_baseline_history_is_a_successful_run(executed):
    for cid, (_, export) in executed.items():
        hist = export / "visible" / "history" / "last_success"
        results = json.loads((hist / "run_results.json").read_text())["results"]
        assert all(r["status"] in ("success", "pass", "no-op") for r in results), cid
        assert "state=success" in (hist / "logs" / "orchestrator.log").read_text()
