"""Simulated orchestrator: ingest raw CSVs into DuckDB, then run `dbt build`.

Each run gets its own warehouse file and dbt target folder, so runs never share
state. The dbt project folder itself is never written to.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import duckdb

PROJECTS_DIR = Path(__file__).resolve().parent / "projects"
DBT_BIN = Path(sys.executable).parent / "dbt"


@dataclass
class BuildResult:
    returncode: int
    run_results: dict
    manifest_path: Path
    stdout: str

    @property
    def statuses(self) -> dict[str, str]:
        """unique_id -> status for every node dbt executed."""
        return {r["unique_id"]: r["status"] for r in self.run_results.get("results", [])}

    @property
    def failed(self) -> dict[str, str]:
        """Every node that did not succeed, including skipped ones."""
        ok = {"success", "pass", "no-op"}  # exposures report no-op
        return {uid: s for uid, s in self.statuses.items() if s not in ok}

    @property
    def errored(self) -> dict[str, str]:
        """Nodes that actually broke (model errors, failing tests), excluding skipped ones."""
        return {uid: s for uid, s in self.statuses.items() if s in {"error", "fail"}}

    @property
    def skipped(self) -> set[str]:
        return {uid for uid, s in self.statuses.items() if s == "skipped"}


def load_raw(db_path: Path, data_dir: Path, tables: list[str] | None = None) -> list[str]:
    """Ingestion task: load CSVs in data_dir into schema `raw` (one table per file).

    tables=None loads every file; otherwise only the named tables are (re)loaded and
    any other raw table keeps whatever the warehouse already held.
    """
    con = duckdb.connect(str(db_path))
    try:
        con.execute("create schema if not exists raw")
        loaded = []
        for csv_path in sorted(Path(data_dir).glob("*.csv")):
            name = csv_path.stem
            if tables is not None and name not in tables:
                continue
            con.execute(
                f"create or replace table raw.{name} as select * from read_csv_auto(?, header = true)",
                [str(csv_path)],
            )
            loaded.append(name)
        return loaded
    finally:
        con.close()


def schema_snapshot(db_path: Path) -> dict[str, dict]:
    """Columns, types and row counts of every table in schema `raw`."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        rows = con.execute(
            "select table_name, column_name, data_type from information_schema.columns "
            "where table_schema = 'raw' order by table_name, ordinal_position"
        ).fetchall()
        snap: dict[str, dict] = {}
        for table, column, dtype in rows:
            snap.setdefault(table, {"columns": {}, "row_count": None})["columns"][column] = dtype
        for table in snap:
            snap[table]["row_count"] = con.execute(f'select count(*) from raw."{table}"').fetchone()[0]
        return snap
    finally:
        con.close()


def dbt(
    command: list[str],
    project: str,
    db_path: Path,
    work_dir: Path,
    project_dir: Path | None = None,
    run_vars: dict | None = None,
) -> subprocess.CompletedProcess:
    """Run a dbt command against `project` with an isolated target and log folder."""
    project_dir = Path(project_dir) if project_dir else PROJECTS_DIR / project
    work_dir = Path(work_dir)
    env = {
        **os.environ,
        "LL_DUCKDB_PATH": str(db_path),
        "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
    }
    args = [
        str(DBT_BIN), "--no-use-colors", *command,
        "--project-dir", str(project_dir),
        "--profiles-dir", str(project_dir),
        "--target-path", str(work_dir / "target"),
        "--log-path", str(work_dir / "logs"),
    ]
    if run_vars:
        args += ["--vars", json.dumps(run_vars)]
    return subprocess.run(args, env=env, capture_output=True, text=True, cwd=work_dir)


def build(
    project: str,
    data_dir: Path,
    work_dir: Path,
    project_dir: Path | None = None,
    run_vars: dict | None = None,
    fresh: bool = True,
    ingest_tables: list[str] | None = None,
) -> BuildResult:
    """Full pipeline run: ingest, then dbt build, against work_dir/warehouse.duckdb.

    fresh=True starts from an empty warehouse. fresh=False keeps whatever is
    already in work_dir/warehouse.duckdb (e.g. yesterday's tables), which is how
    a real daily run behaves.
    """
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    db_path = work_dir / "warehouse.duckdb"
    if fresh and db_path.exists():
        db_path.unlink()
    load_raw(db_path, data_dir, ingest_tables)
    proc = dbt(["build"], project, db_path, work_dir, project_dir, run_vars)
    target = work_dir / "target"
    run_results_path = target / "run_results.json"
    run_results = json.loads(run_results_path.read_text()) if run_results_path.exists() else {}
    return BuildResult(proc.returncode, run_results, target / "manifest.json", proc.stdout)
