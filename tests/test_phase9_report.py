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
