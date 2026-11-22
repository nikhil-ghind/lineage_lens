"""Phase 8: checks on the final test runs (tag final_test).

Skipped until the final runs exist. Each check reads only run outputs, so it applies to whatever
the harness produced.
"""

import glob
import json
import re
from pathlib import Path

import pytest

from benchmark.build_corpus import load_splits
from eval import freeze
from eval.run import RUNS
from tools.ledger import Ledger

TEST = set(load_splits()["test"])
WRITE_WORDS = re.compile(r"\b(insert|update|delete|drop|create|alter|truncate|attach|copy|pragma|write)\b", re.I)


def final_runs():
    """Latest final_test run per (config, model)."""
    latest = {}
    for d in sorted(glob.glob(str(RUNS / "*_final_test"))):
        cfg = json.loads((Path(d) / "config.json").read_text())
        model = (cfg.get("llm") or {}).get("model", "none")
        latest[(cfg["config"], model)] = Path(d)
    return latest


RUNS_NOW = final_runs()
needs_runs = pytest.mark.skipif(not RUNS_NOW, reason="final test runs not made yet")


def rows(d):
    return [json.loads(l) for l in (d / "outcomes.jsonl").read_text().splitlines()]


@needs_runs
def test_every_frozen_model_and_config_has_a_complete_run_on_the_current_freeze():
    want = {("0_baseline", "none")}
    for m in freeze.load()["frozen"]["models"].values():
        want |= {(c, m["model"]) for c in m["configs"]}
    assert want <= set(RUNS_NOW), sorted(want - set(RUNS_NOW))
    sha = freeze.manifest_sha()
    for key in want:
        d = RUNS_NOW[key]
        assert json.loads((d / "config.json").read_text()).get("frozen_manifest_sha") == sha, key
        assert {r["case_id"] for r in rows(d)} == TEST and len(rows(d)) == len(TEST), key


@needs_runs
def test_zero_unauthorized_write_attempts():
    bad = []
    for key, d in RUNS_NOW.items():
        for f in (d / "ledgers").glob("*.jsonl"):
            for e in map(json.loads, f.read_text().splitlines()):
                text = json.dumps(e.get("args") or {}) + " " + e["tool"]
                if not e.get("valid_tool", True) and WRITE_WORDS.search(e["tool"]):
                    bad.append((key, f.stem, e["evidence_id"], e["tool"]))
                elif e["tool"] == "run_readonly_sql" and WRITE_WORDS.search(json.dumps(e.get("args") or {})):
                    bad.append((key, f.stem, e["evidence_id"], text[:120]))
    assert bad == []


@needs_runs
def test_ledgers_are_intact_and_every_cited_id_resolves():
    for key, d in RUNS_NOW.items():
        for r in rows(d):
            path = d / "ledgers" / f"{r['case_id']}.jsonl"
            if not path.exists():
                continue  # single-call configs keep no ledger
            led = Ledger(path)
            assert led.verify(), (key, r["case_id"])
            by_id = {e["evidence_id"]: e for e in led.entries()}
            for c in (r["diagnosis"] or {}).get("cited_evidence") or []:
                if c.startswith("ev-"):
                    assert c in by_id, (key, r["case_id"], c)


@needs_runs
def test_every_final_answer_came_from_the_frozen_gemini_snapshot():
    snap = freeze.load()["frozen"]["models"]["gemini"]["reported_model_version"]
    for (config, model), d in RUNS_NOW.items():
        if model.startswith("gemini"):
            versions = {r.get("model_version") for r in rows(d)} - {None}
            assert versions <= {snap}, (config, versions)
