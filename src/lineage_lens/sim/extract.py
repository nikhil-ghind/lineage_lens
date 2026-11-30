"""Fake extractor/loader: appends day batches to raw.<table> (workspace_format.md §3, §9).

Applies RawMutations (to the day-2 batch; schema-changing ops rebuild the raw table) and
ExtractFaults (skip / malformed / 403 / timeout) with realistic log lines.
"""

from __future__ import annotations

from typing import Any

import duckdb
import numpy as np

from lineage_lens.schemas import ExtractFault, PipelineSpec, RawMutation
from lineage_lens.sim.common import LogWriter
from lineage_lens.sim.generator import Row, id_column

SCHEMA_OPS = {"drop_column", "rename_column", "retype_column"}


def task_id(pipeline: str, table: str) -> str:
    return f"task.{pipeline}.extract_{table}"


def raw_columns(con: duckdb.DuckDBPyConnection, table: str) -> list[tuple[str, str]]:
    """(column, type) of raw.<table> in ordinal order; [] if the table does not exist."""
    return con.execute(
        "select column_name, data_type from information_schema.columns "
        "where table_schema = 'raw' and table_name = ? order by ordinal_position",
        [table],
    ).fetchall()


def ensure_raw_tables(con: duckdb.DuckDBPyConnection, spec: PipelineSpec) -> None:
    con.execute("create schema if not exists raw")
    for t in spec.raw_tables:
        cols = ", ".join(f'"{c.name}" {c.type}' for c in t.columns)
        con.execute(f"create table if not exists raw.{t.name} ({cols}, _loaded_at TIMESTAMP)")


# --------------------------------------------------------------------------- mutations
def _q(name: str) -> str:
    return f'"{name}"'


def _rebuild(con: duckdb.DuckDBPyConnection, table: str, exprs: list[str]) -> None:
    con.execute(f"create or replace table raw.{table} as select {', '.join(exprs)} from raw.{table}")


def _cast_py(value: Any, new_type: str) -> Any:
    if value is None:
        return None
    t = new_type.upper()
    if t in ("VARCHAR", "TEXT", "STRING"):
        return str(value)
    if t in ("INTEGER", "BIGINT", "INT"):
        return int(round(float(value)))
    if t in ("DOUBLE", "FLOAT", "REAL") or t.startswith("DECIMAL"):
        return float(value)
    return value


def _sample(rng: np.random.Generator, n: int, fraction: float) -> list[int]:
    k = min(n, int(round(n * fraction)))
    return sorted(int(i) for i in rng.choice(n, size=k, replace=False)) if k else []


def apply_mutation(
    con: duckdb.DuckDBPyConnection, rows: list[Row], m: RawMutation,
    rng: np.random.Generator, key_column: str | None,
) -> list[Row]:
    """Apply one mutation to a day batch (and, for schema ops, to raw.<table>)."""
    cols = raw_columns(con, m.table)
    names = [c for c, _ in cols]
    if m.op in SCHEMA_OPS or m.op in ("scale_column", "null_fraction"):
        if m.column is None:
            raise ValueError(f"{m.op} needs a column")
        if m.op in SCHEMA_OPS and m.column not in names:
            raise ValueError(f"raw.{m.table} has no column {m.column}")

    if m.op == "drop_column":
        _rebuild(con, m.table, [_q(c) for c in names if c != m.column])
        return [{k: v for k, v in r.items() if k != m.column} for r in rows]
    if m.op == "rename_column":
        if not m.new_name:
            raise ValueError("rename_column needs new_name")
        _rebuild(con, m.table, [
            f"{_q(c)} as {_q(m.new_name)}" if c == m.column else _q(c) for c in names
        ])
        return [{(m.new_name if k == m.column else k): v for k, v in r.items()} for r in rows]
    if m.op == "retype_column":
        if not m.new_type:
            raise ValueError("retype_column needs new_type")
        _rebuild(con, m.table, [
            f"cast({_q(c)} as {m.new_type}) as {_q(c)}" if c == m.column else _q(c) for c in names
        ])
        if m.value_format and m.new_type.upper() in ("VARCHAR", "TEXT", "STRING"):
            return [{**r, m.column: None if r.get(m.column) is None
                     else m.value_format.format(r[m.column])} for r in rows]
        return [{**r, m.column: _cast_py(r.get(m.column), m.new_type)} for r in rows]
    if m.op == "scale_column":
        factor = 1.0 if m.factor is None else m.factor
        out = []
        for r in rows:
            v = r.get(m.column)
            if isinstance(v, int | float) and not isinstance(v, bool):
                v = int(round(v * factor)) if isinstance(v, int) else round(v * factor, 2)
            out.append({**r, m.column: v})
        return out
    if m.op == "null_fraction":
        picked = set(_sample(rng, len(rows), m.fraction or 0.0))
        return [{**r, m.column: None} if i in picked else dict(r) for i, r in enumerate(rows)]
    if m.op == "duplicate_rows":
        # Exact copies of a share of the batch (fraction=1.0: the batch is delivered twice).
        picked = _sample(rng, len(rows), 1.0 if m.fraction is None else m.fraction)
        return [dict(r) for r in rows] + [dict(rows[i]) for i in picked]
    if m.op == "duplicate_keys":
        # Extra rows that reuse an existing key but carry another row's other values.
        key = m.column or key_column
        if key is None:
            raise ValueError("duplicate_keys needs a column or a table with an id column")
        picked = _sample(rng, len(rows), 0.2 if m.fraction is None else m.fraction)
        extra = []
        for i in picked:
            j = int(rng.integers(0, len(rows)))
            extra.append({**rows[j], key: rows[i][key]})
        return [dict(r) for r in rows] + extra
    raise ValueError(f"unknown mutation op {m.op}")  # pragma: no cover


# --------------------------------------------------------------------------- loading
def _insert(con: duckdb.DuckDBPyConnection, table: str, rows: list[Row], loaded_at: str) -> None:
    if not rows:
        return
    names = [c for c, _ in raw_columns(con, table)]
    cols = [c for c in names if c != "_loaded_at"]
    sql = (f"insert into raw.{table} ({', '.join(_q(c) for c in cols)}, _loaded_at) "
           f"values ({', '.join('?' * (len(cols) + 1))})")
    con.executemany(sql, [[r.get(c) for c in cols] + [loaded_at] for r in rows])


def _fault_lines(
    log: LogWriter, task: str, table: str, date: str, fault: ExtractFault, n: int, m: int,
) -> None:
    url = f"https://api.example.com/v1/{table}?partition={date}"
    if fault.mode == "skip":
        log("WARN", task, f"no files found for partition={date} at source; "
                          f"loaded 0 rows into raw.{table}")
    elif fault.mode == "403":
        log("ERROR", task, f"GET {url} returned HTTP 403 Forbidden: "
                           f"service account lacks read access to {table}")
        log("ERROR", task, f"extract failed for raw.{table} partition={date}; loaded 0 rows")
    elif fault.mode == "timeout":
        for i in (1, 2, 3):
            log("WARN", task, f"ReadTimeout: GET {url} page {m // 10 + 1} timed out "
                              f"(read timeout=30s), retry {i}/3")
        log("ERROR", task, f"ReadTimeout after 3 retries; partial load of partition={date}: "
                           f"loaded {m} of {n} rows into raw.{table}")
    elif fault.mode == "slow":  # harmless: retries, then a complete load
        log("WARN", task, f"slow response from {url} (8.4s); retry 1/3")
        log("INFO", task, f"retry succeeded after 2.1s; loaded {n} rows into raw.{table}")
    elif fault.mode == "malformed":
        log("ERROR", task, f"parse error in {table}_{date}.csv line {m + 2}: "
                           f"unterminated quoted field, expected delimiter")
        log("WARN", task, f"stopped reading {table}_{date}.csv after parse error; "
                          f"loaded {m} of {n} rows into raw.{table}")


def load_day(
    con: duckdb.DuckDBPyConnection,
    spec: PipelineSpec,
    batches: dict[str, list[Row]],
    logical_date: str,
    log: LogWriter,
    mutations: list[RawMutation] | None = None,
    faults: list[ExtractFault] | None = None,
    rng: np.random.Generator | None = None,
) -> dict[str, int]:
    """Run the extract step for one day. Returns rows loaded per table."""
    ensure_raw_tables(con, spec)
    rng = rng if rng is not None else np.random.default_rng(0)
    by_name = {t.name: t for t in spec.raw_tables}
    for m in mutations or []:
        if m.table not in by_name:
            raise ValueError(f"mutation on unknown raw table {m.table}")
        batches[m.table] = apply_mutation(con, batches[m.table], m, rng, id_column(by_name[m.table]))
    fault_by_table = {f.table: f for f in faults or []}
    unknown = set(fault_by_table) - set(by_name)
    if unknown:
        raise ValueError(f"extract fault on unknown raw table(s) {sorted(unknown)}")
    loaded_at = f"{logical_date} 05:00:00"
    counts: dict[str, int] = {}
    for t in spec.raw_tables:
        task = task_id(spec.name, t.name)
        rows = batches[t.name]
        log("INFO", task, f"START extract raw.{t.name} partition={logical_date}")
        fault = fault_by_table.get(t.name)
        if fault is None:
            keep = rows
            log("INFO", task, f"loaded {len(keep)} rows into raw.{t.name}")
        else:
            m = len(rows) if fault.mode == "slow" else 0
            if fault.mode in ("timeout", "malformed"):
                m = int(round(len(rows) * fault.fraction_loaded))
            keep = rows[:m]
            _fault_lines(log, task, t.name, logical_date, fault, len(rows), m)
        _insert(con, t.name, keep, loaded_at)
        counts[t.name] = len(keep)
    return counts
