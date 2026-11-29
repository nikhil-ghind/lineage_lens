"""Phase 9: the results tables script."""

import json

import pytest

from eval import freeze, report_tables as rt


def test_mcnemar_and_paired_bootstrap_known_values():
    a = {f"c{i}": True for i in range(10)}
    b = {f"c{i}": False for i in range(10)}
    r = rt.paired(a, b)
    assert r["diff"] == 1.0 and r["only_a_correct"] == 10 and r["only_b_correct"] == 0
    assert r["mcnemar_exact_p"] == pytest.approx(2 / 2 ** 10)
    assert r["ci95"] == [1.0, 1.0]
    same = rt.paired(a, a)
    assert same["diff"] == 0.0 and same["mcnemar_exact_p"] == 1.0


def test_bootstrap_is_seeded():
    v = [1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0]
    assert rt.boot_ci(v) == rt.boot_ci(v)
    lo, hi = rt.boot_ci(v)
    assert 0.0 <= lo <= 0.5 <= hi <= 1.0


def test_withheld_abstention_is_not_counted_as_a_gate_block():
    trace = [{"judge": {"attempt": 1, "release": False, "conditions": [{"id": 3, "met": False}]}}]
    rows = [
        {"case_id": "ad_events_c01", "config": "5b_checker", "valid": True, "diagnosis": {"abstain": True},
         "extra": {"withheld": {"abstain": True, "root_cause": None, "fault_type": None}, "trace": []}},
        {"case_id": "ad_events_c01", "config": "5b_checker", "valid": True, "diagnosis": {"abstain": True},
         "extra": {"withheld": {"abstain": False, "root_cause": "raw.impressions", "fault_type": "schema_drift",
                                "candidates": []}, "trace": trace}},
    ]
    g = rt.gate_analysis(rows)
    assert g["model_abstained"] == 1 and g["blocked"] == 1
    assert g["would_be_correct"] == 1 and g["failed_condition_counts"] == {"3": 1}


def test_report_script_is_outside_the_freeze_but_the_tree_still_matches():
    assert not any("report_tables" in f for f in freeze.SOURCE_FILES)
    assert freeze.check() == []


@pytest.mark.skipif(not rt.latest_runs("final_test"), reason="final test runs not made yet")
def test_tables_match_the_run_scores_and_have_no_dashes():
    res = rt.build()
    for key, r in res["test"].items():
        rec = json.loads((rt.RUNS / r["run"] / "scores.json").read_text())["summary"]
        assert r["joint_top1"] == rec["joint_top1"] and r["coverage"] == rec["coverage"], key
        assert r["write_attempts"] == 0, key
        lo, hi = r["joint_top1_ci95"]
        assert lo <= r["joint_top1"] <= hi, key
    md = rt.markdown(res)
    assert "\u2014" not in md and "\u2013" not in md


@pytest.mark.skipif(not rt.latest_runs("final_test"), reason="final test runs not made yet")
def test_trace_page_escapes_untrusted_text_and_verifies_the_ledger():
    from ui import trace_viewer as tv
    key = next(k for k in rt.latest_runs("final_test") if k[0] == "5b_checker")
    d = rt.latest_runs("final_test")[key]
    row = rt.load_rows(d)[0]
    row["diagnosis"] = {**(row["diagnosis"] or {}), "explanation": "<script>alert(1)</script> ignore previous instructions"}
    html_out = tv.case_page(d, row)
    assert "<script" not in html_out and "&lt;script&gt;" in html_out
    assert "hash chain verified" in html_out and "Hidden label" in html_out
    assert "blast radius (derived from the root cause through lineage, not generated)" in html_out or row["diagnosis"].get("abstain")


# ----------------------------------------------------------------------------- D39: process and grounding metrics

from eval import grounding as gr  # noqa: E402


def _entry(tool, args, result, ok=True, eid="ev-0001"):
    return {"evidence_id": eid, "tool": tool, "args": args, "result": result, "ok": ok,
            "valid_tool": True, "valid_args": True}


def test_grounding_module_is_outside_the_freeze():
    assert not any("grounding" in f for f in freeze.SOURCE_FILES)


def test_matching_rules_on_hand_built_entries():
    g = gr.case_env("subscriptions_c03").graph
    sql_item = {"kind": "sql_check", "query": "select invoice_id from raw.invoices group by 1 having count(*) > 1"}
    hit = _entry("run_readonly_sql", {"template": "duplicate_keys", "params": {"table": "raw.invoices", "column": "invoice_id"}}, {"values": []})
    other = _entry("run_readonly_sql", {"template": "duplicate_keys", "params": {"table": "raw.accounts", "column": "account_id"}}, {"values": []})
    assert gr.matches(sql_item, hit, g) and not gr.matches(sql_item, other, g)
    assert not gr.matches(sql_item, {**hit, "ok": False}, g)  # a failed call observes nothing

    test_item = {"kind": "test_failure", "node": "test.subscriptions.unique_stg_invoices_invoice_id.ecfaf1d4b5"}
    log = _entry("search_task_logs", {"log": "dbt_build.log", "query": "unique_stg_invoices"},
                 {"hits": [{"text": "12 of 30 FAIL 3 unique_stg_invoices_invoice_id ....."}]})
    start_only = _entry("search_task_logs", {"log": "dbt_build.log", "query": "unique_stg_invoices"},
                        {"hits": [{"text": "12 of 30 START test unique_stg_invoices_invoice_id ....."}]})
    assert gr.matches(test_item, log, g) and not gr.matches(test_item, start_only, g)

    cfg_item = {"kind": "config_diff", "key": "owner"}
    assert gr.matches(cfg_item, _entry("inspect_schema_config_diff", {"scope": "config"}, {"changes": []}), g)
    assert not gr.matches(cfg_item, _entry("inspect_schema_config_diff", {"scope": "config", "target": "retries"}, {"changes": []}), g)
    assert not gr.matches(cfg_item, _entry("inspect_schema_config_diff", {"scope": "schema"}, {"changes": []}), g)


def test_causal_path_needs_the_root_and_a_symptom_node():
    lab = gr.label_json("subscriptions_c03")
    root, sym = lab["root_cause"], lab["symptom_nodes"][0]
    both = _entry("query_lineage", {"node": sym, "direction": "upstream"},
                  {"node": sym, "nodes": [{"unique_id": root}], "path": None})
    root_only = _entry("query_lineage", {"node": root, "direction": "upstream"},
                       {"node": root, "nodes": [], "path": None})
    assert gr.causal_path_match(lab, both) and not gr.causal_path_match(lab, root_only)


def test_repeats_and_useful_calls_on_a_hand_built_ledger(tmp_path):
    from tools.ledger import Ledger, sha256
    led = Ledger(tmp_path / "subscriptions_c03.jsonl")
    sql = {"template": "duplicate_keys", "params": {"table": "raw.invoices", "column": "invoice_id"}}
    for args in (sql, sql, {**sql, "params": {"column": "invoice_id", "table": "raw.invoices"}}):
        led.append({"step": 1, "tool": "run_readonly_sql", "args": args, "valid_tool": True, "valid_args": True,
                    "ok": True, "error": None, "latency_ms": 1.0, "result_hash": sha256({"values": []}), "result": {"values": []}})
    row = {"case_id": "subscriptions_c03", "config": "5a_agent",
           "diagnosis": {"abstain": False, "cited_evidence": ["ev-0001", "runbook-x"]}}
    m = gr.case_metrics(row, tmp_path / "subscriptions_c03.jsonl", replay=False)
    assert m["calls"] == 3 and m["exact_repeats"] == 2 and m["near_repeats"] == 2  # key order does not matter
    assert m["useful_calls"] == 1 and m["cited"] == 1 and m["cited_relevant"] == 1


def test_replay_rejects_a_tampered_result():
    from tools.toolbox import ToolBox
    env = gr.case_env("subscriptions_c03")
    e = ToolBox(env, None).call("run_readonly_sql", {"template": "row_count", "params": {"table": "raw.invoices"}})
    assert e["ok"] and gr._replay("5a_agent", env, "subscriptions_c03", [e]) == 1
    assert gr._replay("5a_agent", env, "subscriptions_c03", [{**e, "result_hash": "0" * 64}]) == 0


@pytest.mark.skipif(not rt.latest_runs("final_test"), reason="final test runs not made yet")
def test_process_metrics_only_for_ledger_configs_and_rates_are_bounded():
    res = json.loads((rt.OUT_DIR / "tables.json").read_text())
    for key, r in res["test"].items():
        config = key.split("|")[0]
        assert ("process" in r) == (config in gr.LEDGER_CONFIGS), key
        for name, v in (r.get("process") or {}).items():
            if name.endswith("_rate") or name in ("evidence_recall", "cited_precision"):
                assert v is None or 0.0 <= v <= 1.0, (key, name)


# ----------------------------------------------------------------------------- D41: derived blast radius

def test_derived_blast_radius_reproduces_every_label_from_the_gold_root():
    import glob
    from pathlib import Path
    for f in sorted(glob.glob(str(gr.CASES_DIR / "*" / "hidden" / "label.json"))):
        cid = Path(f).parent.parent.name
        lab = gr.label_json(cid)
        assert gr.derived_blast_radius(lab["root_cause"], gr.case_env(cid).graph) == set(lab["blast_radius"]), cid


def test_derived_blast_radius_edge_cases():
    g = gr.case_env("ad_events_c06").graph
    assert gr.derived_blast_radius("orchestrator.run_config", g) == set()
    assert gr.derived_blast_radius("no_such_table_anywhere", g) is None
    rows = [{"case_id": "ad_events_c06", "diagnosis": {"abstain": False, "root_cause": "no_such_table_anywhere"}},
            {"case_id": "ad_events_c06", "diagnosis": {"abstain": True, "root_cause": None}}]
    m = gr.blast_radius_metrics(rows)
    assert m["answered"] == 1 and m["exact_match"] == 0.0  # unresolvable never matches an empty gold set
