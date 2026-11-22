"""Phase 7: freeze manifest and exact replay.

The replay tests rerun a configuration with a client whose transport raises, so every model reply
must come from the prompt-hash cache, and compare the result row by row with the recorded run.
"""

import glob
import json
from pathlib import Path

import pytest

from agent import prompts
from eval import freeze
from eval.run import RUNS, run
from llm.client import LLMClient


def test_tree_matches_the_frozen_manifest():
    assert freeze.check() == []


def test_a_prompt_edit_after_the_freeze_is_detected(monkeypatch):
    monkeypatch.setattr(prompts, "PLANNER_SYSTEM", prompts.PLANNER_SYSTEM + " changed")
    assert any(d.startswith("prompt_shas.PLANNER_SYSTEM") for d in freeze.check())


def test_a_weight_edit_after_the_freeze_is_detected():
    frozen = freeze.load()
    frozen["frozen"]["retrieval"]["weights"]["rerank"]["lineage"] = 0.9
    assert any("weights.rerank.lineage" in d for d in freeze.check(frozen))


def test_frozen_run_refuses_a_drifted_tree(monkeypatch, tmp_path):
    monkeypatch.setattr(prompts, "CRITIC_SYSTEM", prompts.CRITIC_SYSTEM + " changed")
    with pytest.raises(RuntimeError, match="CRITIC_SYSTEM"):
        run("0_baseline", ["orders_c01"], None, out_root=tmp_path, frozen=True)


def test_frozen_models_cover_the_planned_configs():
    m = freeze.load()["frozen"]["models"]
    assert set(m["qwen"]["configs"]) == {"4_rerank", "5b_checker", "5c_critic"}
    assert {"5b_checker", "5c_critic"} <= set(m["gemini"]["configs"])
    assert m["qwen"]["num_ctx"] and m["qwen"]["thinking"] is None


def test_baseline_rerun_is_identical(tmp_path):
    a = run("0_baseline", ["orders_c01", "orders_c06"], None, out_root=tmp_path, tag="a")
    b = run("0_baseline", ["orders_c01", "orders_c06"], None, out_root=tmp_path, tag="b")
    rows = lambda d: [json.loads(l)["diagnosis"] for l in (d / "outcomes.jsonl").read_text().splitlines()]
    assert rows(a) == rows(b)


def _no_backend(request):
    raise AssertionError("cache miss: a replay must not reach the model")


def _latest(pattern):
    hits = sorted(glob.glob(str(RUNS / pattern)))
    return Path(hits[-1]) if hits else None


@pytest.mark.parametrize("config", ["4_rerank", "5b_checker"])
def test_qwen_dev_run_replays_exactly_from_cache(config, tmp_path):
    rec = _latest(f"*_{config}_ollama-qwen3.5_9b_frozen_dev")
    if rec is None:
        pytest.skip("no recorded frozen Qwen dev run on this machine")
    cfg = json.loads((rec / "config.json").read_text())
    if cfg.get("frozen_manifest_sha") != freeze.manifest_sha():
        pytest.skip("latest recorded run was made under an earlier freeze")
    llm = LLMClient("ollama", "qwen3.5:9b", thinking=None, transport=_no_backend,
                    max_output_tokens=cfg["llm"]["max_output_tokens"])
    out = run(config, cfg["cases"], llm, out_root=tmp_path, tag="replay")
    keep = ("case_id", "diagnosis", "valid", "retrieved", "evidence_ids")
    load = lambda d: [{k: r.get(k) for k in keep} for r in map(json.loads, (d / "outcomes.jsonl").read_text().splitlines())]
    assert load(out) == load(rec)
    s_old, s_new = (json.loads((d / "scores.json").read_text())["summary"] for d in (rec, out))
    for k in ("joint_top1", "joint_top3", "coverage", "fault_type_macro_f1", "recall_at_k"):
        assert s_old[k] == s_new[k], k


def test_every_run_folder_has_a_snapshot_and_outcomes():
    for d in RUNS.iterdir():
        if d.is_dir() and d.name[:8].isdigit() and "tune" not in d.name:
            assert (d / "config.json").exists() and (d / "outcomes.jsonl").exists(), d.name
