"""Unintended join fan-out: a model edit changes its grain or join key, so rows multiply.

Reference fix: revert the edit.
"""

from benchmark.faults.base import Workspace, edit_once, model_path

FAULT_TYPE = "join_fanout"


def targets(p: dict) -> list[str]:
    return [f"project/models/{p['layer']}/{p['model']}.sql"]


def inject(ws: Workspace, p: dict) -> None:
    path = model_path(ws, p["model"])
    for find, replace in p["edits"]:
        edit_once(path, find, replace)


def fix(ws: Workspace, clean: Workspace, p: dict) -> tuple[str, str]:
    path = model_path(ws, p["model"])
    for find, replace in reversed(p["edits"]):
        edit_once(path, replace, find)
    return "code_patch", p["fix_description"]


def describe(p: dict, run_date) -> dict:
    m, key = p["model"], p["key"]
    return {
        "root_cause": m,
        "evidence": [
            {"id": "E1", "kind": "test_failure", "node": p.get("symptom_test", f"unique_{m}_{key}"),
             "claim": f"{m} no longer has one row per {key}"},
            {"id": "E2", "kind": "code_diff", "node": m, "expect": "changed",
             "claim": f"{m} SQL changed since the last successful run"},
            {"id": "E3", "kind": "sql_check", "expect": "rows", "expect_fixed": "empty",
             "query": f"select {key}, count(*) as n from main.{m} group by {key} having count(*) > 1",
             "claim": f"{m} has several rows per {key}"},
            {"id": "E4", "kind": "sql_check", "expect": "empty", "expect_fixed": "empty",
             "query": p["inputs_unique_query"],
             "claim": f"the inputs of {m} have unique keys, so the duplication is created inside {m}"},
        ],
        "alternatives": [
            {"hypothesis": "an upstream extract delivered duplicate keys", "ruled_out_by": ["E4"]},
        ],
        "assertions": [f"select {key} from main.{m} group by {key} having count(*) > 1", *p.get("extra_assertions", [])],
    }
