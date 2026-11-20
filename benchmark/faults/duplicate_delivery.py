"""Duplicate delivery: the run date's slice of an extract is delivered twice.

If the staging model has a unique test, it catches the duplicates directly;
otherwise they surface downstream (a join or aggregate check).
Reference fix: make the staging model idempotent by keeping one row per key.
"""

from benchmark.faults.base import Workspace, model_path, read_csv, write_csv

FAULT_TYPE = "duplicate_delivery"


def targets(p: dict) -> list[str]:
    return [f"data/{p['table']}.csv"]


def inject(ws: Workspace, p: dict) -> None:
    path = ws.data_dir / f"{p['table']}.csv"
    header, rows = read_csv(path)
    col = header.index(p["date_column"])
    dup = [list(r) for r in rows if r[col].startswith(p["date"])]
    if not dup:
        raise ValueError("no rows on the duplicated date")
    write_csv(path, header, rows + dup)


def fix(ws: Workspace, clean: Workspace, p: dict) -> tuple[str, str]:
    path = model_path(ws, p["staging_model"])
    text = path.read_text().rstrip("\n")
    path.write_text(
        text + f"\nqualify row_number() over (partition by {p['key']} order by {p['date_column']}) = 1\n"
    )
    return "code_patch", (
        f"The {p['date']} slice of raw.{p['table']} was delivered twice. Deduplicate in "
        f"{p['staging_model']} on {p['key']} so reloads are idempotent, and ask the source team "
        f"why the slice was resent."
    )


def describe(p: dict, run_date) -> dict:
    t, key, d, dc, stg = p["table"], p["key"], p["date"], p["date_column"], p["staging_model"]
    return {
        "root_cause": f"raw.{t}",
        "evidence": [
            {"id": "E1", "kind": "test_failure", "node": p.get("symptom_test", f"unique_{stg}_{key}"),
             "claim": p.get("symptom_claim", f"{stg}.{key} is no longer unique")},
            {"id": "E2", "kind": "sql_check", "expect": "rows", "expect_fixed": "any",
             "query": f"select {key}, count(*) as n from raw.{t} group by {key} having count(*) > 1",
             "claim": f"raw.{t} contains repeated {key} values"},
            {"id": "E3", "kind": "sql_check", "expect": "empty", "expect_fixed": "any",
             "query": (f"select {key} from raw.{t} where {key} in (select {key} from raw.{t} group by {key} "
                       f"having count(*) > 1) and cast({dc} as date) <> date '{d}'"),
             "claim": f"every repeated row belongs to the {d} slice"},
            {"id": "E4", "kind": "code_diff", "node": stg, "expect": "unchanged",
             "claim": f"{stg} SQL is unchanged since the last successful run"},
            {"id": "E5", "kind": "log_match", "log": "orchestrator.log",
             "pattern": rf"loaded table=raw\.{t} rows=\d+",
             "claim": f"the ingest log reports the raw.{t} row count for this load"},
        ],
        "alternatives": [
            {"hypothesis": f"a code change to {stg} introduced a fan-out", "ruled_out_by": ["E4"]},
            {"hypothesis": "duplicates are spread over history (a long-standing key problem)", "ruled_out_by": ["E3"]},
        ],
        "assertions": [f"select {key} from main.{stg} group by {key} having count(*) > 1", *p.get("extra_assertions", [])],
    }
