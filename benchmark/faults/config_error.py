"""Configuration error (off-graph): an orchestrator setting changes, the data is fine.

Examples: the run date offset changes, so the DAG asks dbt for a date whose data
cannot have landed yet; or a table is dropped from the ingest list, so it silently
keeps yesterday's contents. Either way the symptom matches a late partition.
Reference fix: restore the setting.
"""

from benchmark.faults.base import Workspace

FAULT_TYPE = "config_error"


def targets(p: dict) -> list[str]:
    return ["run_config.json"]


def inject(ws: Workspace, p: dict) -> None:
    cfg = ws.run_config()
    cfg[p["key"]] = p["value"]
    ws.write_run_config(cfg)


def fix(ws: Workspace, clean: Workspace, p: dict) -> tuple[str, str]:
    cfg = ws.run_config()
    cfg[p["key"]] = clean.run_config()[p["key"]]
    ws.write_run_config(cfg)
    return "config_change", p["fix_description"]


def describe(p: dict, run_date) -> dict:
    chk = p["check"]
    return {
        "root_cause": "orchestrator.run_config",
        "evidence": [
            {"id": "E1", "kind": "test_failure", "node": p["symptom_test"],
             "claim": p.get("symptom_claim", "the run date partition check fails")},
            {"id": "E2", "kind": "config_diff", "key": p["key"], "expect": "changed",
             "claim": f"{p['key']} changed since the last successful run"},
            {"id": "E3", "kind": "log_match", "log": "orchestrator.log", "pattern": p["log_pattern"],
             "expect": p.get("log_expect", "present"), "claim": p["log_claim"]},
            {"id": "E4", "kind": "sql_check", "expect": chk["expect"], "expect_fixed": chk.get("expect_fixed", "any"),
             "query": chk["query"], "claim": chk["claim"]},
        ],
        "alternatives": [{"hypothesis": p["alt_hypothesis"], "ruled_out_by": p.get("alt_ruled_out_by", ["E2", "E4"])}],
        "assertions": p.get("extra_assertions", []),
    }
