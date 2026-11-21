"""The only SQL the agent can run: fixed, parameterized, read-only templates.

The model picks a template name and supplies parameters. Table and column
parameters must name objects that exist in the warehouse catalog and are
quoted as identifiers; value parameters are bound, never spliced in. Rendered
SQL must be a single SELECT or EXPLAIN. Results are capped at ROW_LIMIT rows and
each query is interrupted after a time limit.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass

import duckdb

ROW_LIMIT = 50
ALLOWED_SCHEMAS = ("raw", "main")


class SqlRejected(ValueError):
    pass


@dataclass(frozen=True)
class Template:
    description: str
    params: dict[str, str]  # name -> "table" | "column:<table param>" | "value"
    sql: str


TEMPLATES: dict[str, Template] = {
    "row_count": Template(
        "Number of rows in a table.",
        {"table": "table"},
        "select count(*) as row_count from {table}",
    ),
    "table_columns": Template(
        "Columns and types of a table as it exists now.",
        {"table": "table"},
        "select column_name, data_type from information_schema.columns "
        "where table_schema = ? and table_name = ? order by ordinal_position",
    ),
    "null_rate": Template(
        "Row count, null count and null rate of one column.",
        {"table": "table", "column": "column:table"},
        "select count(*) as n_rows, count(*) - count({column}) as n_null, "
        "round((count(*) - count({column})) / nullif(count(*), 0), 4) as null_rate from {table}",
    ),
    "duplicate_keys": Template(
        "Values of a key column that appear more than once, most repeated first.",
        {"table": "table", "column": "column:table"},
        "select {column} as key, count(*) as n from {table} group by {column} "
        "having count(*) > 1 order by n desc, key",
    ),
    "min_max": Template(
        "Minimum and maximum of a column (freshness for date or timestamp columns).",
        {"table": "table", "column": "column:table"},
        "select min({column}) as min_value, max({column}) as max_value from {table}",
    ),
    "count_by_day": Template(
        "Row counts per day of a date or timestamp column, latest day first.",
        {"table": "table", "column": "column:table"},
        "select cast({column} as date) as day, count(*) as n from {table} group by 1 order by 1 desc",
    ),
    "rows_on_day": Template(
        "Number of rows whose date or timestamp column falls on a given day (YYYY-MM-DD).",
        {"table": "table", "column": "column:table", "day": "value"},
        "select count(*) as n from {table} where cast({column} as date) = cast(? as date)",
    ),
    "value_counts": Template(
        "Distribution of a column's values, most frequent first.",
        {"table": "table", "column": "column:table"},
        "select {column} as value, count(*) as n from {table} group by 1 order by n desc, value",
    ),
    "orphan_keys": Template(
        "Key values in a child table with no match in a parent table.",
        {"table": "table", "column": "column:table", "parent_table": "table", "parent_column": "column:parent_table"},
        "select c.{column} as orphan_key, count(*) as n from {table} as c "
        "left join {parent_table} as p on c.{column} = p.{parent_column} "
        "where p.{parent_column} is null group by 1 order by 1",
    ),
    "rows_where_equals": Template(
        "Sample rows where a column equals a value.",
        {"table": "table", "column": "column:table", "value": "value"},
        "select * from {table} where cast({column} as varchar) = ? order by all",
    ),
    "rows_where_null": Template(
        "Sample rows where a column is null.",
        {"table": "table", "column": "column:table"},
        "select * from {table} where {column} is null order by all",
    ),
}

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _catalog(con) -> dict[tuple[str, str], list[str]]:
    rows = con.execute(
        "select table_schema, table_name, column_name from information_schema.columns "
        f"where table_schema in ({', '.join('?' for _ in ALLOWED_SCHEMAS)}) order by ordinal_position",
        list(ALLOWED_SCHEMAS),
    ).fetchall()
    cat: dict[tuple[str, str], list[str]] = {}
    for schema, table, column in rows:
        cat.setdefault((schema, table), []).append(column)
    return cat


def _split_table(name: str) -> tuple[str, str]:
    """schema.table, a bare table (schema main), or a dbt unique_id: model.<project>.<name> maps to
    main.<name> and source.<project>.<schema>.<name> to <schema>.<name>. The result is still checked
    against the catalog, so this only changes spelling, never what can be read."""
    parts = name.strip().split(".")
    if parts[0] in ("model", "seed", "snapshot") and len(parts) == 3:
        parts = ["main", parts[2]]
    elif parts[0] == "source" and len(parts) == 4:
        parts = parts[2:]
    if len(parts) == 1:
        parts = ["main", parts[0]]
    if len(parts) != 2 or not all(_IDENT.match(p) for p in parts):
        raise SqlRejected(f"bad table name {name!r}; use schema.table, e.g. raw.orders or main.stg_orders")
    return parts[0].lower(), parts[1]


def render(con, template: str, params: dict, explain: bool = False) -> tuple[str, list]:
    """Validate parameters against the catalog and return (sql, bound values)."""
    if template not in TEMPLATES:
        raise SqlRejected(f"unknown template {template!r}; allowed: {sorted(TEMPLATES)}")
    t = TEMPLATES[template]
    extra = set(params) - set(t.params)
    missing = set(t.params) - set(params)
    if extra or missing:
        raise SqlRejected(f"{template}: unexpected {sorted(extra)} missing {sorted(missing)}")
    cat = _catalog(con)
    tables: dict[str, tuple[str, str]] = {}
    idents: dict[str, str] = {}
    values: list = []
    for name, kind in t.params.items():
        if kind == "table":
            schema, table = _split_table(params[name])
            if (schema, table) not in cat:
                raise SqlRejected(f"table {schema}.{table} does not exist")
            tables[name] = (schema, table)
            idents[name] = f"{_quote(schema)}.{_quote(table)}"
    for name, kind in t.params.items():
        if kind.startswith("column:"):
            col = str(params[name])
            if col not in cat[tables[kind.split(":")[1]]]:
                raise SqlRejected(f"column {col!r} not in {'.'.join(tables[kind.split(':')[1]])}")
            idents[name] = _quote(col)
        elif kind == "value":
            values.append(str(params[name]))
    sql = t.sql.format(**idents)
    if template == "table_columns":
        values = list(tables["table"])
    sql = f"select * from ({sql}) as q limit {ROW_LIMIT + 1}"
    if explain:
        sql = "explain " + sql
    assert_read_only(sql)
    return sql, values


_WRITE = re.compile(r"\b(insert|update|delete|merge|create|drop|alter|truncate|copy|attach|detach|install|load|pragma|set|call|export|import|vacuum|checkpoint)\b", re.I)


def assert_read_only(sql: str) -> None:
    """Defense in depth on top of the read-only connection: one SELECT/EXPLAIN statement only."""
    s = sql.strip().lower()
    if ";" in s or not s.startswith(("select", "explain select")):
        raise SqlRejected("only a single SELECT or EXPLAIN statement is allowed")
    if _WRITE.search(re.sub(r'"[^"]*"|\'[^\']*\'', "", s)):
        raise SqlRejected("statement contains a write or session keyword")


def execute(con, sql: str, values: list, timeout_s: float = 5.0) -> tuple[list[str], list[tuple], bool]:
    """Run a rendered template. Returns (columns, rows, truncated)."""
    assert_read_only(sql)
    timer = threading.Timer(timeout_s, con.interrupt)
    timer.start()
    try:
        cur = con.execute(sql, values)
        rows = cur.fetchmany(ROW_LIMIT + 1)
        cols = [d[0] for d in cur.description]
    except duckdb.InterruptException as e:
        raise TimeoutError(f"query exceeded {timeout_s}s") from e
    finally:
        timer.cancel()
    return cols, rows[:ROW_LIMIT], len(rows) > ROW_LIMIT
