"""Schema drift: an upstream extract renames a column, or changes its type, without notice.

kind=rename      : header renamed. The first model that selects the old name fails.
kind=type_change : numeric values arrive as text (a unit suffix is appended), so the
                   column loads as VARCHAR and the first arithmetic or cast on it fails.
If the staging model is a pass-through (select *), the failure surfaces one or more
hops downstream of staging (error_model), not in staging itself.
Reference fix: adapt the staging model to the new shape.
"""

from benchmark.faults.base import Workspace, edit_once, model_path, read_csv, write_csv

FAULT_TYPE = "schema_drift"


def targets(p: dict) -> list[str]:
    return [f"data/{p['table']}.csv"]


def inject(ws: Workspace, p: dict) -> None:
    path = ws.data_dir / f"{p['table']}.csv"
    header, rows = read_csv(path)
    col = header.index(p["column"])
    if p.get("kind", "rename") == "rename":
        header[col] = p["new_name"]
    else:
        for r in rows:
            r[col] = f"{r[col]}{p['value_suffix']}"
    write_csv(path, header, rows)


def fix(ws: Workspace, clean: Workspace, p: dict) -> tuple[str, str]:
    edit_once(model_path(ws, p["staging_model"]), p["fix_find"], p["fix_replace"])
    if p.get("kind", "rename") == "rename":
        what = f"was renamed to {p['new_name']} upstream"
        how = f"select {p['new_name']} and alias it back to {p['column']}"
    else:
        what = f"now arrives as text with a {p['value_suffix'].strip()!r} suffix"
        how = f"parse the number out of the text and cast it back to a numeric type"
    return "code_patch", (
        f"Source column raw.{p['table']}.{p['column']} {what}. Update {p['staging_model']} to {how}."
    )


def describe(p: dict, run_date) -> dict:
    t, c, stg = p["table"], p["column"], p["staging_model"]
    err = p.get("error_model", stg)
    kind = p.get("kind", "rename")
    ev = [
        {"id": "E1", "kind": "model_error", "node": err, "claim": f"{err} fails to build"},
        {"id": "E2", "kind": "log_match", "log": "dbt_build.log", "pattern": p.get("error_pattern", f'Binder Error: Column "{c}"'),
         "claim": f"the build error concerns column {c}"},
    ]
    if kind == "rename":
        new = p["new_name"]
        ev += [
            {"id": "E3", "kind": "schema_diff", "table": t, "column": c, "expect": "removed",
             "claim": f"raw.{t}.{c} existed in the last successful run and is gone now"},
            {"id": "E4", "kind": "schema_diff", "table": t, "column": new, "expect": "added",
             "claim": f"raw.{t} has a new column {new}"},
        ]
        alt = [{"hypothesis": f"raw.{t} failed to load", "ruled_out_by": ["E4"]}]
    else:
        ev += [
            {"id": "E3", "kind": "schema_diff", "table": t, "column": c, "expect": "type_changed",
             "claim": f"raw.{t}.{c} changed type since the last successful run"},
            {"id": "E4", "kind": "sql_check", "expect": "rows", "expect_fixed": "any",
             "query": f"select {c} from raw.{t} where try_cast({c} as double) is null and {c} is not null",
             "claim": f"raw.{t}.{c} holds non-numeric text"},
        ]
        alt = [{"hypothesis": f"bad values were introduced by a model, not by the extract", "ruled_out_by": ["E3", "E4"]}]
    ev.append({"id": "E5", "kind": "code_diff", "node": err, "expect": "unchanged",
               "claim": f"{err} SQL is unchanged since the last successful run"})
    if err != stg:
        ev.append({"id": "E6", "kind": "code_diff", "node": stg, "expect": "unchanged",
                   "claim": f"{stg} SQL is unchanged since the last successful run"})
    alt.insert(0, {"hypothesis": f"a code change to {err} broke it",
                   "ruled_out_by": ["E5"] + (["E6"] if err != stg else [])})
    return {
        "root_cause": f"raw.{t}",
        "evidence": ev,
        "alternatives": alt,
        "assertions": [f"select 1 from (select count(*) as n from main.{err}) where n = 0", *p.get("extra_assertions", [])],
    }
