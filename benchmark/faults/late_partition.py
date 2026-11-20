"""Late or missing partition: the run date's rows of one extract have not landed.

Other extracts for the same day did land, so dependent tables reference keys
that are missing from this one. The failure shows either on a partition check
or downstream, where the missing rows break a reconciliation.
Reference fix: wait for / backfill the late partition and rerun.
"""

from benchmark.faults.base import Workspace, read_csv, restore_file, write_csv

FAULT_TYPE = "late_partition"


def targets(p: dict) -> list[str]:
    return [f"data/{p['table']}.csv"]


def inject(ws: Workspace, p: dict) -> None:
    path = ws.data_dir / f"{p['table']}.csv"
    header, rows = read_csv(path)
    col = header.index(p["date_column"])
    kept = [r for r in rows if not r[col].startswith(p["date"])]
    if len(kept) == len(rows):
        raise ValueError("no rows on the missing date")
    write_csv(path, header, kept)


def fix(ws: Workspace, clean: Workspace, p: dict) -> tuple[str, str]:
    restore_file(ws, clean, f"data/{p['table']}.csv")
    return "data_redelivery", (
        f"The {p['date']} partition of raw.{p['table']} had not landed when the run started. "
        f"Backfill the partition once it arrives and rerun."
    )


def describe(p: dict, run_date) -> dict:
    t, dc, d = p["table"], p["date_column"], p["date"]
    return {
        "root_cause": f"raw.{t}",
        "evidence": [
            {"id": "E1", "kind": "test_failure", "node": p["symptom_test"],
             "claim": p.get("symptom_claim", "the run date partition check fails")},
            {"id": "E2", "kind": "sql_check", "expect": "rows", "expect_fixed": "empty",
             "query": f"select max({dc}) as latest from raw.{t} having max(cast({dc} as date)) < date '{d}'",
             "claim": f"raw.{t} has no rows for {d}"},
            {"id": "E3", "kind": "sql_check", "expect": "rows", "expect_fixed": "empty",
             "query": p["orphan_query"],
             "claim": f"other extracts for {d} landed and reference keys missing from raw.{t}"},
            {"id": "E4", "kind": "config_diff", "key": "run_date_offset_days", "expect": "unchanged",
             "claim": "the run date configuration is unchanged"},
            {"id": "E5", "kind": "config_diff", "key": "ingest_tables", "expect": "unchanged",
             "claim": "the set of ingested tables is unchanged"},
            {"id": "E6", "kind": "log_match", "log": "orchestrator.log", "pattern": rf"loaded table=raw\.{t} rows=\d+",
             "claim": f"raw.{t} was reloaded in this run"},
        ],
        "alternatives": [
            {"hypothesis": "the orchestrator passed the wrong run date", "ruled_out_by": ["E4"]},
            {"hypothesis": f"the ingest job skipped raw.{t}", "ruled_out_by": ["E5", "E6"]},
            {"hypothesis": f"there was genuinely no activity on {d}", "ruled_out_by": ["E3"]},
        ],
        "assertions": [
            f"select 1 from (select count(*) as n from raw.{t} where cast({dc} as date) = date '{d}') where n = 0",
        ],
    }
