"""Null rate spike: an extract arrives with a column nulled out for a share of rows.

No test sits on the nulled column itself, so the failure surfaces downstream.
Reference fix: redeliver the clean extract.
"""

import random

from benchmark.faults.base import Workspace, read_csv, restore_file, write_csv

FAULT_TYPE = "null_rate_spike"


def targets(p: dict) -> list[str]:
    return [f"data/{p['table']}.csv"]


def chosen_rows(n_rows: int, p: dict) -> list[int]:
    rng = random.Random(p.get("seed", 0))
    k = max(1, round(n_rows * p["fraction"]))
    return sorted(rng.sample(range(n_rows), k))


def inject(ws: Workspace, p: dict) -> None:
    path = ws.data_dir / f"{p['table']}.csv"
    header, rows = read_csv(path)
    col = header.index(p["column"])
    for i in chosen_rows(len(rows), p):
        rows[i][col] = ""
    write_csv(path, header, rows)


def fix(ws: Workspace, clean: Workspace, p: dict) -> tuple[str, str]:
    restore_file(ws, clean, f"data/{p['table']}.csv")
    return "data_redelivery", (
        f"The raw.{p['table']} extract arrived with {p['column']} null for about "
        f"{round(p['fraction'] * 100)} percent of rows. Re-request the extract from the source and reload it."
    )


def describe(p: dict, run_date) -> dict:
    t, c, alt = p["table"], p["column"], p["alt_check"]
    return {
        "root_cause": f"raw.{t}",
        "evidence": [
            {"id": "E1", "kind": "test_failure", "node": p["symptom_test"], "claim": p["symptom_claim"]},
            {"id": "E2", "kind": "sql_check", "expect": "rows", "expect_fixed": "empty",
             "query": f"select * from raw.{t} where {c} is null", "claim": f"raw.{t}.{c} has nulls"},
            {"id": "E3", "kind": "sql_check", "expect": "rows", "expect_fixed": "empty",
             "query": p["impact_query"], "claim": p["impact_claim"]},
            {"id": "E4", "kind": "sql_check", "expect": alt.get("expect", "empty"),
             "expect_fixed": alt.get("expect_fixed", alt.get("expect", "empty")),
             "query": alt["query"], "claim": alt["claim"]},
            {"id": "E5", "kind": "schema_diff", "table": t, "column": c, "expect": "unchanged",
             "claim": f"raw.{t} schema is unchanged"},
        ],
        "alternatives": [
            {"hypothesis": alt["hypothesis"], "ruled_out_by": ["E4"]},
            {"hypothesis": f"the raw.{t} schema changed", "ruled_out_by": ["E5"]},
        ],
        "assertions": [f"select * from raw.{t} where {c} is null", *p.get("extra_assertions", [])],
    }
