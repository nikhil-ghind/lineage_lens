"""schema_drift injector: a raw column is dropped, renamed or retyped (BUILD_PLAN.md §3.3).

Modes:
    drop    (schema_drift)         params: table, column
    rename  (schema_drift)         params: table, column, new_name
    retype  (numeric_type_change)  params: table, column, value_format [, new_type]

Root cause = the source node of the raw table (workspace_format.md §8). These are data
faults from the upstream system, so the plan has no change_entries.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import yaml

from lineage_lens.schemas import FaultPlan, RawMutation, Workspace


def pipeline_name(ws: Workspace) -> str:
    return yaml.safe_load((ws.project_dir / "dbt_project.yml").read_text())["name"]


def source_node(pipeline: str, table: str) -> str:
    return f"source.{pipeline}.raw.{table}"


def inject(ws: Workspace, params: dict[str, Any], rng: np.random.Generator) -> FaultPlan:
    mode = params["mode"]
    table, column = params["table"], params["column"]
    root = source_node(pipeline_name(ws), table)
    if mode == "drop":
        return FaultPlan(
            fault_type="schema_drift", root_cause_component=root,
            description=f"From day 2 the upstream system stops sending column {column} "
                        f"in raw.{table}.",
            reference_fix={"kind": "data_patch",
                           "description": f"restore column {column} in raw.{table} "
                                          f"and reload the day-2 batch"},
            raw_mutations=[RawMutation(table=table, op="drop_column", column=column)],
        )
    if mode == "rename":
        new = params["new_name"]
        return FaultPlan(
            fault_type="schema_drift", root_cause_component=root,
            description=f"From day 2 the upstream system renames column {column} to {new} "
                        f"in raw.{table}.",
            reference_fix={"kind": "data_patch",
                           "description": f"rename {new} back to {column} in raw.{table} "
                                          f"(or map it in the staging model) and reload day 2"},
            raw_mutations=[RawMutation(table=table, op="rename_column", column=column,
                                       new_name=new)],
        )
    if mode == "retype":
        new_type = params.get("new_type", "VARCHAR")
        fmt = params["value_format"]
        return FaultPlan(
            fault_type="numeric_type_change", root_cause_component=root,
            description=f"From day 2 column {column} in raw.{table} arrives as {new_type} "
                        f"text formatted like {fmt!r} instead of a number.",
            reference_fix={"kind": "data_patch",
                           "description": f"reload day-2 raw.{table} with {column} as a "
                                          f"plain numeric value"},
            raw_mutations=[RawMutation(table=table, op="retype_column", column=column,
                                       new_type=new_type, value_format=fmt)],
        )
    raise ValueError(f"schema_drift: unknown mode {mode!r}")


# Hand-checked parameter sets (see tests/sim/injectors/test_schema_data.py).
CANDIDATES: dict[str, dict[str, list[dict[str, Any]]]] = {
    "toy": {
        "drop": [
            {"table": "orders", "column": "status"},
            {"table": "payments", "column": "method"},
        ],
        "rename": [
            {"table": "customers", "column": "name", "new_name": "full_name"},
            {"table": "payments", "column": "amount", "new_name": "amount_usd"},
        ],
        "retype": [
            {"table": "payments", "column": "amount", "value_format": "{:.2f} USD"},
            {"table": "payments", "column": "amount", "value_format": "${:,.2f}"},
        ],
    },
    "shop": {
        "drop": [
            {"table": "orders", "column": "quantity"},
            {"table": "customers", "column": "region"},
            {"table": "payments", "column": "method"},
        ],
        "rename": [
            {"table": "customers", "column": "name", "new_name": "customer_name"},
            {"table": "products", "column": "category", "new_name": "product_category"},
            {"table": "payments", "column": "payment_date", "new_name": "paid_at"},
        ],
        "retype": [
            {"table": "payments", "column": "amount", "value_format": "{:.2f} USD"},
            {"table": "products", "column": "unit_price", "value_format": "${:,.2f}"},
        ],
    },
    "rides": {
        "drop": [
            {"table": "trips", "column": "duration_min"},
            {"table": "drivers", "column": "vehicle_type"},
            {"table": "fares", "column": "payment_type"},
        ],
        "rename": [
            {"table": "riders", "column": "home_city", "new_name": "city"},
            {"table": "trips", "column": "trip_status", "new_name": "status"},
            {"table": "fares", "column": "tip_amount", "new_name": "tip"},
        ],
        "retype": [
            {"table": "fares", "column": "fare_amount", "value_format": "{:.2f} USD"},
            {"table": "fares", "column": "tip_amount", "value_format": "${:.2f}"},
            {"table": "trips", "column": "distance_km", "value_format": "{:.1f} km"},
        ],
    },
    "saas": {
        "drop": [
            {"table": "accounts", "column": "industry"},
            {"table": "subscriptions", "column": "seats"},
            {"table": "invoices", "column": "invoice_status"},
        ],
        "rename": [
            {"table": "events", "column": "event_type", "new_name": "type"},
            {"table": "invoices", "column": "amount_usd", "new_name": "amount"},
            {"table": "accounts", "column": "region", "new_name": "geo"},
        ],
        "retype": [
            {"table": "invoices", "column": "amount_usd", "value_format": "{:.2f} USD"},
            {"table": "invoices", "column": "amount_usd", "value_format": "USD {:,.2f}"},
        ],
    },
}
