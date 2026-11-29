"""Healthy 2-day dbt build for the held-out rides and saas pipelines.

Uses a minimal test-only generator (the real one lives in lineage_lens.sim) that reads
generator.yaml and implements the ColumnSpec kinds documented in schemas.py.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import duckdb
import numpy as np
import pytest
import yaml

from lineage_lens.schemas import PipelineSpec, RawTableSpec

PIPELINES = Path(__file__).resolve().parents[2] / "pipelines"
DBT = str(Path(sys.executable).with_name("dbt"))
DAYS = {1: "2026-03-01", 2: "2026-03-02"}
OK = {"success", "pass", "no-op"}


def generate_day(spec: PipelineSpec, day: int, rng: np.random.Generator,
                 max_ids: dict[str, int]) -> dict[str, list[dict]]:
    """One day's batch per raw table. `max_ids` tracks the largest id loaded so far."""
    out: dict[str, list[dict]] = {}
    for table in spec.raw_tables:
        id_col = next(c.name for c in table.columns if c.kind == "id")
        start = max_ids.get(table.name, 0)
        rows = []
        for k in range(table.rows_per_day):
            row: dict = {id_col: start + k + 1}
            for col in table.columns:
                p = col.params
                if col.kind == "id":
                    continue
                if col.kind == "fk":
                    row[col.name] = int(rng.integers(1, max_ids[p["table"]] + 1))
                elif col.kind == "int_range":
                    row[col.name] = int(rng.integers(p["low"], p["high"] + 1))
                elif col.kind == "float_range":
                    row[col.name] = round(float(rng.uniform(p["low"], p["high"])), 2)
                elif col.kind == "choice":
                    w = p.get("weights")
                    w = None if w is None else np.asarray(w, dtype=float) / sum(w)
                    row[col.name] = p["values"][int(rng.choice(len(p["values"]), p=w))]
                elif col.kind == "day_date":
                    row[col.name] = DAYS[day]
                elif col.kind == "label":
                    row[col.name] = f"{p['prefix']}_{row[id_col]:03d}"
            row["_loaded_at"] = f"{DAYS[day]}T05:00:00Z"
            rows.append(row)
        max_ids[table.name] = start + table.rows_per_day
        out[table.name] = rows
    return out


def load(con: duckdb.DuckDBPyConnection, table: RawTableSpec, rows: list[dict]) -> None:
    ddl = ", ".join(f"{c.name} {c.type}" for c in table.columns)
    con.execute("create schema if not exists raw")
    con.execute(f"create table if not exists raw.{table.name} ({ddl}, _loaded_at TIMESTAMP)")
    cols = [c.name for c in table.columns] + ["_loaded_at"]
    con.executemany(
        f"insert into raw.{table.name} ({', '.join(cols)}) values ({', '.join('?' * len(cols))})",
        [[r[c] for c in cols] for r in rows],
    )


def dbt_build(project: Path, db: Path, day: int) -> dict[str, str]:
    env = {**os.environ, "LL_DUCKDB_PATH": str(db), "DBT_SEND_ANONYMOUS_USAGE_STATS": "false"}
    subprocess.run(
        [DBT, "build", "--project-dir", str(project), "--profiles-dir", str(project),
         "--vars", json.dumps({"logical_date": DAYS[day]}), "--quiet"],
        env=env, check=False, capture_output=True, text=True,
    )
    results = json.loads((project / "target" / "run_results.json").read_text())
    return {r["unique_id"]: r["status"] for r in results["results"]}


def row_count(db: Path, model: str, date_col: str, day: int) -> int:
    con = duckdb.connect(str(db), read_only=True)
    n = con.execute(f"select count(*) from main.{model} where {date_col} = ?",
                    [DAYS[day]]).fetchone()[0]
    con.close()
    return n


@pytest.mark.slow
@pytest.mark.parametrize("name", ["rides", "saas"])
def test_pipeline_builds_clean_two_days(tmp_path, name):
    project = tmp_path / "project"
    shutil.copytree(PIPELINES / name, project, ignore=shutil.ignore_patterns("target", "logs"))
    spec = PipelineSpec.model_validate(yaml.safe_load((project / "generator.yaml").read_text()))
    assert spec.name == name
    assert len(spec.raw_tables) == 4
    assert len(list((project / "models").rglob("*.sql"))) in range(10, 16)

    db = tmp_path / "w.duckdb"
    rng = np.random.default_rng(7)
    max_ids: dict[str, int] = {}
    for day in (1, 2):
        batch = generate_day(spec, day, rng, max_ids)
        con = duckdb.connect(str(db))
        for table in spec.raw_tables:
            load(con, table, batch[table.name])
        con.close()
        statuses = dbt_build(project, db, day)
        assert statuses and set(statuses.values()) <= OK, (day, statuses)

    # every ll_monitor model passes the day-2 row-count check (<= 30% change)
    manifest = json.loads((project / "target" / "manifest.json").read_text())
    monitored = [(n["name"], n["meta"]["ll_monitor"]["date_column"])
                 for n in manifest["nodes"].values()
                 if n["resource_type"] == "model" and "ll_monitor" in n.get("meta", {})]
    assert len(monitored) >= 2
    for model, col in monitored:
        d1, d2 = row_count(db, model, col, 1), row_count(db, model, col, 2)
        assert d1 > 0 and abs(d2 - d1) / d1 <= 0.30, (model, d1, d2)
    assert sum(1 for e in manifest["exposures"].values()) == 2
