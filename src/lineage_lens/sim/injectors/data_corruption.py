"""data_corruption injector: bad values or duplicate rows in a day-2 batch (BUILD_PLAN.md §3.3).

Modes:
    nulls         (null_spike)          params: table, column, fraction
    dup_batch     (duplicate_delivery)  params: table [, fraction=1.0]
    dup_dim_keys  (join_fanout)         params: table, fraction [, column=<id column>]

Root cause (workspace_format.md §8): the source node for nulls and dup_dim_keys, the
table's extract task for dup_batch. The extract log stays normal (only the row count in
the usual "loaded N rows" line changes). Data faults carry no change_entries.

Known: for dup_dim_keys the staging `unique` test on the dimension fails before the mart
join, so the alert usually lands on the staging model, which is still downstream of the
root.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from lineage_lens.schemas import FaultPlan, RawMutation, Workspace
from lineage_lens.sim.extract import task_id
from lineage_lens.sim.injectors.schema_drift import pipeline_name, source_node


def inject(ws: Workspace, params: dict[str, Any], rng: np.random.Generator) -> FaultPlan:
    mode = params["mode"]
    table = params["table"]
    pipeline = pipeline_name(ws)
    if mode == "nulls":
        column, frac = params["column"], float(params["fraction"])
        return FaultPlan(
            fault_type="null_spike", root_cause_component=source_node(pipeline, table),
            description=f"{frac:.0%} of the day-2 raw.{table} rows arrive with a NULL "
                        f"{column}.",
            reference_fix={"kind": "data_patch",
                           "description": f"re-deliver day-2 raw.{table} with {column} "
                                          f"populated"},
            raw_mutations=[RawMutation(table=table, op="null_fraction", column=column,
                                       fraction=frac)],
        )
    if mode == "dup_batch":
        frac = float(params.get("fraction", 1.0))
        return FaultPlan(
            fault_type="duplicate_delivery", root_cause_component=task_id(pipeline, table),
            description=f"The extract task for {table} loads the day-2 batch twice, so "
                        f"raw.{table} holds duplicate rows for day 2.",
            reference_fix={"kind": "data_patch",
                           "description": f"delete the duplicated day-2 rows from raw.{table} "
                                          f"and make the {table} load idempotent"},
            raw_mutations=[RawMutation(table=table, op="duplicate_rows", fraction=frac)],
        )
    if mode == "dup_dim_keys":
        frac = float(params["fraction"])
        column = params.get("column")
        return FaultPlan(
            fault_type="join_fanout", root_cause_component=source_node(pipeline, table),
            description=f"The day-2 raw.{table} batch contains duplicate "
                        f"{column or 'primary'} keys, so joins to it fan out.",
            reference_fix={"kind": "data_patch",
                           "description": f"deduplicate day-2 raw.{table} on its key "
                                          f"and reload"},
            raw_mutations=[RawMutation(table=table, op="duplicate_keys", column=column,
                                       fraction=frac)],
        )
    raise ValueError(f"data_corruption: unknown mode {mode!r}")


# Hand-checked parameter sets (see tests/sim/injectors/test_schema_data.py).
CANDIDATES: dict[str, dict[str, list[dict[str, Any]]]] = {
    "toy": {
        "nulls": [
            {"table": "orders", "column": "customer_id", "fraction": 0.3},
            {"table": "orders", "column": "customer_id", "fraction": 0.1},
        ],
        "dup_batch": [
            {"table": "orders"},
            {"table": "payments"},
        ],
        "dup_dim_keys": [
            {"table": "customers", "fraction": 0.4},
        ],
    },
    "shop": {
        "nulls": [
            {"table": "orders", "column": "customer_id", "fraction": 0.3},
            {"table": "orders", "column": "customer_id", "fraction": 0.1},
        ],
        "dup_batch": [
            {"table": "orders"},
            {"table": "payments"},
        ],
        "dup_dim_keys": [
            {"table": "customers", "fraction": 0.3},
            {"table": "products", "fraction": 0.4},
        ],
    },
    "rides": {
        "nulls": [
            {"table": "trips", "column": "driver_id", "fraction": 0.2},
            {"table": "trips", "column": "rider_id", "fraction": 0.1},
            {"table": "trips", "column": "driver_id", "fraction": 0.5},
        ],
        "dup_batch": [
            {"table": "trips"},
            {"table": "fares"},
        ],
        "dup_dim_keys": [
            {"table": "drivers", "fraction": 0.3},
            {"table": "riders", "fraction": 0.2},
        ],
    },
    "saas": {
        "nulls": [
            {"table": "subscriptions", "column": "account_id", "fraction": 0.3},
            {"table": "invoices", "column": "subscription_id", "fraction": 0.1},
        ],
        "dup_batch": [
            {"table": "invoices"},
            {"table": "events"},
        ],
        "dup_dim_keys": [
            {"table": "accounts", "fraction": 0.3},
            {"table": "subscriptions", "fraction": 0.4},
        ],
    },
}
