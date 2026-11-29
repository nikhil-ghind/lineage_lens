"""Healthy 2-day build of the shop pipeline.

Uses a minimal, test-only generator (the real one lives in sim/generator.py) that
implements the ColumnSpec kinds documented in schemas.py.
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

SHOP = Path(__file__).resolve().parents[2] / "pipelines" / "shop"
DAYS = {1: "2026-03-01", 2: "2026-03-02"}
DBT = str(Path(sys.executable).with_name("dbt"))


def gen_table(t: RawTableSpec, day: int, n_ids: dict[str, int],
              rng: np.random.Generator) -> list[dict]:
    """One day's batch. n_ids[table] = ids generated so far (all days, this day included)."""
    id_col = next(c.name for c in t.columns if c.kind == "id")
    start = (day - 1) * t.rows_per_day
    rows = []
    for i in range(t.rows_per_day):
        row: dict = {}
        for c in t.columns:
            p = c.params
            if c.kind == "id":
                v = start + i + 1
            elif c.kind == "fk":
                v = int(rng.integers(1, n_ids[p["table"]] + 1))
            elif c.kind == "int_range":
                v = int(rng.integers(p["low"], p["high"] + 1))
            elif c.kind == "float_range":
                v = round(float(rng.uniform(p["low"], p["high"])), 2)
            elif c.kind == "choice":
                w = p.get("weights")
                w = None if w is None else np.asarray(w, dtype=float) / sum(w)
                v = p["values"][int(rng.choice(len(p["values"]), p=w))]
            elif c.kind == "day_date":
                v = DAYS[day]
            else:  # label, filled after the id is known
                continue
            row[c.name] = v
        for c in t.columns:
            if c.kind == "label":
                row[c.name] = f"{c.params['prefix']}_{row[id_col]:03d}"
        row["_loaded_at"] = f"{DAYS[day]}T05:00:00Z"
        rows.append(row)
    return rows


def load_day(db: Path, spec: PipelineSpec, day: int, rng: np.random.Generator) -> None:
    con = duckdb.connect(str(db))
    con.execute("create schema if not exists raw")
    n_ids: dict[str, int] = {}
    for t in spec.raw_tables:  # load order: referenced tables first
        n_ids[t.name] = day * t.rows_per_day
        ddl = ", ".join(f"{c.name} {c.type}" for c in t.columns) + ", _loaded_at TIMESTAMP"
        con.execute(f"create table if not exists raw.{t.name} ({ddl})")
        rows = gen_table(t, day, n_ids, rng)
        cols = list(rows[0])
        con.executemany(
            f"insert into raw.{t.name} ({', '.join(cols)}) values ({', '.join('?' * len(cols))})",
            [[r[c] for c in cols] for r in rows],
        )
    con.close()


def run_dbt(project: Path, db: Path, day: int) -> dict[str, str]:
    env = {**os.environ, "LL_DUCKDB_PATH": str(db), "DBT_SEND_ANONYMOUS_USAGE_STATS": "false"}
    proc = subprocess.run(
        [DBT, "build", "--project-dir", str(project), "--profiles-dir", str(project),
         "--vars", json.dumps({"logical_date": DAYS[day]}), "--quiet"],
        env=env, capture_output=True, text=True, check=False,
    )
    results = json.loads((project / "target" / "run_results.json").read_text())
    statuses = {r["unique_id"]: r["status"] for r in results["results"]}
    assert set(statuses.values()) <= {"success", "pass", "no-op"}, (statuses, proc.stdout, proc.stderr)
    return statuses


def daily_count(db: Path, table: str, col: str, day: int) -> int:
    con = duckdb.connect(str(db), read_only=True)
    n = con.execute(f"select count(*) from main.{table} where {col} = ?", [DAYS[day]]).fetchone()[0]
    con.close()
    return n


@pytest.mark.slow
def test_shop_builds_clean_on_two_days(tmp_path):
    spec = PipelineSpec.model_validate(yaml.safe_load((SHOP / "generator.yaml").read_text()))
    assert spec.name == "shop" and len(spec.raw_tables) == 4
    project = tmp_path / "project"
    shutil.copytree(SHOP, project, ignore=shutil.ignore_patterns("target", "logs"))
    db = tmp_path / "warehouse.duckdb"
    rng = np.random.default_rng(7)

    load_day(db, spec, 1, rng)
    day1 = run_dbt(project, db, 1)
    load_day(db, spec, 2, rng)
    day2 = run_dbt(project, db, 2)

    models = [u for u in day2 if u.startswith("model.shop.")]
    assert 10 <= len(models) <= 15
    assert day1.keys() == day2.keys()

    # ll_monitor row counts are stable day to day (the row_count monitor allows 30%)
    manifest = json.loads((project / "target" / "manifest.json").read_text())
    monitored = [(n["name"], n["meta"]["ll_monitor"]["date_column"])
                 for n in manifest["nodes"].values()
                 if n["resource_type"] == "model" and (n.get("meta") or {}).get("ll_monitor")]
    assert len(monitored) >= 2
    for name, col in monitored:
        n1, n2 = daily_count(db, name, col, 1), daily_count(db, name, col, 2)
        assert n1 > 0 and abs(n2 - n1) / n1 <= 0.30, (name, n1, n2)
