"""run_readonly_sql: named SQL templates only (A15). No free-form SQL.

Identifiers (table, column, day_column) are checked against ctx.allowed_tables and
double-quoted; values (day, value, limit) are bound parameters.
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from lineage_lens.schemas import ToolContext
from lineage_lens.tools.base import BaseTool, ToolError, ToolInput
from lineage_lens.tools.context import resolve_table, table_to_node
from lineage_lens.tools.guard import (
    MAX_ROWS,
    SQL_TEMPLATES,
    check_template_args,
    quote_ident,
    quote_table,
    sanitize,
    truncate_rows,
)

_NEEDS_COLUMN = {"null_rate", "duplicate_keys", "distinct_values"}
_OBS_ROWS = 15


class SqlParams(ToolInput):
    day_column: str | None = Field(
        default=None, description="column used for per-day grouping/filtering "
        "(default: _loaded_at, else the table's only *date* column)")
    by_day: bool = Field(default=False, description="null_rate: one row per day")
    day: str | None = Field(default=None, description="ISO date filter, e.g. '2026-03-02'")
    value: str | int | float | None = Field(
        default=None, description="sample_rows: only rows where column = value")
    is_null: bool = Field(default=False, description="sample_rows: only rows where column IS NULL")
    limit: int = Field(default=20, ge=1, le=MAX_ROWS)


def _default_day_column(cols: set[str]) -> str | None:
    if "_loaded_at" in cols:
        return "_loaded_at"
    dated = sorted(c for c in cols if "date" in c.lower())
    return dated[0] if len(dated) == 1 else None


class RunReadonlySql(BaseTool):
    name = "run_readonly_sql"
    description = (
        "Run one named read-only SQL template on the warehouse (no free-form SQL). "
        "template: row_count_by_day | null_rate | duplicate_keys | freshness | "
        "distinct_values | sample_rows. table: 'raw.<name>' or 'main.<model>' (a lineage "
        "node id also works). column: required for null_rate, duplicate_keys, "
        "distinct_values; optional for freshness (default _loaded_at) and sample_rows. "
        "params: {day_column, by_day, day, value, is_null, limit<=50}. "
        "Returns at most 50 rows and the SQL that was run."
    )

    class Input(ToolInput):
        template: str = Field(description=" | ".join(SQL_TEMPLATES))
        table: str = Field(min_length=1)
        column: str | None = None
        params: SqlParams = Field(default_factory=SqlParams)

    def _run(self, ctx: ToolContext, args: Input) -> tuple[Any, str, list[str]]:
        allowed = ctx.allowed_tables
        table = resolve_table(args.table, allowed, ctx.graph)
        check_template_args(args.template, table, args.column, allowed)
        p = args.params
        cols = allowed[table]
        if args.template in _NEEDS_COLUMN and args.column is None:
            raise ToolError(f"template {args.template} needs a column")
        if args.template == "freshness" and args.column is None and "_loaded_at" not in cols:
            raise ToolError(f"{table} has no _loaded_at column; pass a timestamp column")

        day_col = p.day_column or _default_day_column(cols)
        if p.day_column is not None:
            check_template_args(args.template, table, p.day_column, allowed)
        needs_day = args.template == "row_count_by_day" or p.by_day or p.day is not None
        if needs_day and day_col is None:
            raise ToolError(f"{table} has no obvious day column; pass params.day_column "
                            f"(one of: {', '.join(sorted(cols))})")

        sql, binds = self._build(args.template, quote_table(table),
                                 quote_ident(args.column) if args.column else None,
                                 quote_ident(day_col) if day_col else None, p)
        cur = ctx.con.execute(sql, binds)
        names = [d[0] for d in cur.description]
        rows = [dict(zip(names, r, strict=True)) for r in cur.fetchmany(MAX_ROWS + 1)]
        rows, truncated = truncate_rows(rows)

        data = {"template": args.template, "table": table, "column": args.column,
                "day_column": day_col if needs_day else None, "sql": sql, "binds": binds,
                "columns": names, "rows": rows, "truncated": truncated}
        lines = [f"{args.template} on {table}" + (f".{args.column}" if args.column else "")
                 + f": {len(rows)} row(s){' (truncated to 50)' if truncated else ''}",
                 f"SQL: {sql}" + (f"  binds={binds}" if binds else ""),
                 " | ".join(names)]
        body = "\n".join(" | ".join(_fmt(r[n]) for n in names) for r in rows[:_OBS_ROWS])
        if body:
            lines.append(sanitize(body))
        if len(rows) > _OBS_ROWS:
            lines.append(f"... {len(rows) - _OBS_ROWS} more row(s) in the evidence data")
        return data, "\n".join(lines), [table_to_node(ctx.graph, table)]

    @staticmethod
    def _build(template: str, t: str, c: str | None, dc: str | None, p: SqlParams
               ) -> tuple[str, list[Any]]:
        binds: list[Any] = []
        where: list[str] = []
        if p.day is not None and dc is not None:
            where.append(f"CAST({dc} AS DATE) = CAST(? AS DATE)")
            binds.append(p.day)

        def w(extra: list[str] | None = None) -> str:
            conds = where + (extra or [])
            return f" WHERE {' AND '.join(conds)}" if conds else ""

        if template == "row_count_by_day":
            return (f"SELECT CAST({dc} AS DATE) AS day, COUNT(*) AS row_count FROM {t}{w()} "
                    f"GROUP BY 1 ORDER BY 1", binds)
        if template == "null_rate":
            agg = (f"COUNT(*) AS row_count, COUNT(*) - COUNT({c}) AS null_count, "
                   f"ROUND((COUNT(*) - COUNT({c})) / GREATEST(COUNT(*), 1), 4) AS null_rate")
            if p.by_day:
                return (f"SELECT CAST({dc} AS DATE) AS day, {agg} FROM {t}{w()} "
                        f"GROUP BY 1 ORDER BY 1", binds)
            return f"SELECT {agg} FROM {t}{w()}", binds
        if template == "duplicate_keys":
            return (f"SELECT {c} AS key, COUNT(*) AS n FROM {t}{w([f'{c} IS NOT NULL'])} "
                    f"GROUP BY 1 HAVING COUNT(*) > 1 ORDER BY n DESC, key LIMIT ?",
                    binds + [p.limit])
        if template == "freshness":
            col = c or '"_loaded_at"'
            return (f"SELECT MAX({col}) AS newest, MIN({col}) AS oldest, COUNT(*) AS row_count "
                    f"FROM {t}{w()}", binds)
        if template == "distinct_values":
            return (f"SELECT {c} AS value, COUNT(*) AS n FROM {t}{w()} "
                    f"GROUP BY 1 ORDER BY n DESC, value NULLS FIRST LIMIT ?", binds + [p.limit])
        if template == "sample_rows":
            extra: list[str] = []
            if c is not None and p.is_null:
                extra.append(f"{c} IS NULL")
            elif c is not None and p.value is not None:
                extra.append(f"CAST({c} AS VARCHAR) = CAST(? AS VARCHAR)")
                binds.append(p.value)
            return f"SELECT * FROM {t}{w(extra)} ORDER BY ALL LIMIT ?", binds + [p.limit]
        raise ToolError(f"unknown template {template}")  # pragma: no cover - guard checks first


def _fmt(v: Any) -> str:
    return "NULL" if v is None else str(v)
