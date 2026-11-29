"""Builds the ToolContext the executor hands to every tool (§5.4)."""

from __future__ import annotations

import duckdb

from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import Retriever, ToolContext, Workspace

ALLOWED_SCHEMAS = ("raw", "main")


def open_warehouse(ws: Workspace) -> duckdb.DuckDBPyConnection:
    """Open warehouse.duckdb read-only with external access (files, HTTP, extensions) off."""
    return duckdb.connect(
        str(ws.warehouse_path), read_only=True, config={"enable_external_access": False}
    )


def warehouse_schema(con: duckdb.DuckDBPyConnection) -> dict[str, dict[str, str]]:
    """{"<schema>.<table>": {"<column>": "<TYPE>"}} for the allowed schemas."""
    rows = con.execute(
        "select table_schema, table_name, column_name, data_type "
        "from information_schema.columns "
        "where table_catalog = current_database() and table_schema in (?, ?) "
        "order by 1, 2, ordinal_position",
        list(ALLOWED_SCHEMAS),
    ).fetchall()
    out: dict[str, dict[str, str]] = {}
    for schema, table, column, dtype in rows:
        out.setdefault(f"{schema}.{table}", {})[column] = dtype
    return out


def make_context(
    ws: Workspace, graph: LineageGraph, retriever: Retriever | None
) -> ToolContext:
    con = open_warehouse(ws)
    allowed = {t: set(cols) for t, cols in warehouse_schema(con).items()}
    return ToolContext(
        observable_dir=ws.observable,
        con=con,
        graph=graph,
        retriever=retriever,  # type: ignore[arg-type]  # None -> retrieve tool returns ok=False
        allowed_tables=allowed,
    )


def table_to_node(graph: LineageGraph, table: str) -> str | None:
    """'raw.orders' -> 'source.<p>.raw.orders'; 'main.fct_orders' -> 'model.<p>.fct_orders'."""
    if "." not in table:
        return None
    schema, name = table.split(".", 1)
    for node_id in graph.nodes:
        parts = node_id.split(".")
        if schema == "main" and len(parts) == 3 and parts[0] in ("model", "snapshot", "seed") \
                and parts[2] == name:
            return node_id
        if schema != "main" and len(parts) == 4 and parts[0] == "source" \
                and parts[2] == schema and parts[3] == name:
            return node_id
    return None


def node_to_table(graph: LineageGraph, node_id: str) -> str | None:
    """Inverse of table_to_node (extract tasks map to the raw table they produce)."""
    parts = node_id.split(".")
    if parts[0] == "source" and len(parts) == 4:
        return f"{parts[2]}.{parts[3]}"
    if parts[0] in ("model", "snapshot", "seed") and len(parts) == 3:
        return f"main.{parts[2]}"
    if parts[0] == "task" and len(parts) == 3 and parts[2].startswith("extract_"):
        return f"raw.{parts[2].removeprefix('extract_')}"
    return None


def resolve_table(table: str, allowed: dict[str, set[str]], graph: LineageGraph) -> str:
    """Accept 'raw.orders', a lineage node id, or an unambiguous bare name like 'fct_orders'.

    Returns the input unchanged when it cannot be resolved (the guard then rejects it).
    """
    if table in allowed:
        return table
    if table in graph:
        mapped = node_to_table(graph, table)
        if mapped in allowed:
            return mapped  # type: ignore[return-value]
    matches = [t for t in allowed if t.split(".", 1)[1] == table]
    return matches[0] if len(matches) == 1 else table
