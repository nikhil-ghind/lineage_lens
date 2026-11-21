"""Benign distractors: concurrent changes and anomalies that did not cause the failure.

Real incidents rarely come with exactly one thing changed since the last success.
Each case adds one or two of these on top of its fault, so an investigator has to
decide which change actually reaches the failing node. Every distractor is proven
harmless by execution (casework.validate_run):

  - clean workspace + distractors alone builds and passes every test
  - broken workspace (fault + distractors) fails exactly as the spec says
  - fixed workspace (distractors kept) passes, hidden assertions hold

Kinds (params in the spec under "distractors"):
  config_change   {key, value}                 benign run config key (retries, owner, ...)
  model_comment   {model, text}                comment-only edit at the top of a model
  raw_add_column  {table, column, value}       new constant column appended to a raw extract
  raw_null_noise  {table, column, fraction, seed}  nulls in a raw column nothing downstream uses
"""

from __future__ import annotations

import random

from benchmark.faults.base import Workspace, model_path, read_csv, write_csv

KINDS = ("config_change", "model_comment", "raw_add_column", "raw_null_noise")
# Run config keys that do not change what the pipeline computes.
BENIGN_CONFIG_KEYS = ("retries", "owner")


def apply(ws: Workspace, d: dict) -> None:
    k = d["kind"]
    if k == "config_change":
        if d["key"] not in BENIGN_CONFIG_KEYS:
            raise ValueError(f"config distractor must use a benign key, not {d['key']}")
        cfg = ws.run_config()
        if cfg.get(d["key"]) == d["value"]:
            raise ValueError(f"config distractor does not change {d['key']}")
        cfg[d["key"]] = d["value"]
        ws.write_run_config(cfg)
    elif k == "model_comment":
        path = model_path(ws, d["model"])
        path.write_text(f"-- {d['text']}\n" + path.read_text())
    elif k == "raw_add_column":
        path = ws.data_dir / f"{d['table']}.csv"
        header, rows = read_csv(path)
        if d["column"] in header:
            raise ValueError(f"{d['table']} already has {d['column']}")
        write_csv(path, header + [d["column"]], [r + [str(d["value"])] for r in rows])
    elif k == "raw_null_noise":
        path = ws.data_dir / f"{d['table']}.csv"
        header, rows = read_csv(path)
        i = header.index(d["column"])
        rng = random.Random(d["seed"])
        n = max(1, round(len(rows) * d["fraction"]))
        for r in rng.sample(range(len(rows)), n):
            rows[r][i] = ""
        write_csv(path, header, rows)
    else:
        raise ValueError(k)


def evidence(d: dict, idx: int) -> dict:
    """One observation showing the distractor is visible to an investigator (kept in the label)."""
    eid = f"D{idx}"
    k = d["kind"]
    if k == "config_change":
        return {"id": eid, "kind": "config_diff", "key": d["key"], "expect": "changed",
                "claim": f"run config {d['key']} changed since the last success"}
    if k == "model_comment":
        return {"id": eid, "kind": "code_diff", "node": d["model"], "expect": "changed",
                "claim": f"{d['model']} SQL changed since the last success (comment only)"}
    if k == "raw_add_column":
        return {"id": eid, "kind": "schema_diff", "table": d["table"], "column": d["column"], "expect": "added",
                "claim": f"raw.{d['table']} gained a new column {d['column']}"}
    if k == "raw_null_noise":
        return {"id": eid, "kind": "sql_check", "expect": "rows", "expect_fixed": "rows",
                "query": f"select 1 from raw.{d['table']} where {d['column']} is null limit 1",
                "claim": f"raw.{d['table']}.{d['column']} has nulls"}
    raise ValueError(k)


def describe(d: dict) -> tuple[str, str]:
    """(hypothesis an investigator might form, why it is benign)."""
    k = d["kind"]
    if k == "config_change":
        return (f"The change to run config {d['key']} caused the failure",
                f"{d['key']} does not affect which data is loaded or how it is transformed")
    if k == "model_comment":
        return (f"The recent edit to {d['model']} caused the failure",
                "the edit only adds a SQL comment; the compiled logic is unchanged")
    if k == "raw_add_column":
        return (f"The new column {d['column']} on raw.{d['table']} caused the failure",
                "no downstream model logic or test uses the new column")
    if k == "raw_null_noise":
        return (f"Nulls in raw.{d['table']}.{d['column']} caused the failure",
                f"{d['column']} is not used by any tested model output")
    raise ValueError(k)


def touches(d: dict) -> tuple[str, str]:
    """(component short name, file area) the distractor modifies, used to keep it off the fault's target."""
    k = d["kind"]
    if k == "config_change":
        return ("orchestrator.run_config", "run_config.json")
    if k == "model_comment":
        return (d["model"], f"model:{d['model']}")
    return (f"raw.{d['table']}", f"data/{d['table']}.csv")
