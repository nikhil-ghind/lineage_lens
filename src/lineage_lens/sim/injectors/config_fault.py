"""config_fault injector: classes 8 (stale_incremental) and 13 (config_error).

Modes:
    watermark  override `incremental_watermark` to a later date, so the incremental
               `model` loads no day-2 rows and its row_count monitor fails.
               params: {"model": <incremental model>, "value": <ISO date>}
    var        override a dbt var (usually a list of accepted values) so the `model`
               that filters on it drops most day-2 rows and a downstream row_count
               monitor fails.
               params: {"model": <filtering model>, "var": <var name>, "value": <new value>}

Root cause (workspace_format.md §8): the model whose incremental logic or var is wrong.
"""

from __future__ import annotations

import hashlib
from typing import Any

import numpy as np
import yaml

from lineage_lens.schemas import ChangeEntry, FaultPlan, Workspace
from lineage_lens.sim.common import ts

AUTHORS = ["dana@example.com", "lee@example.com", "sam@example.com", "kim@example.com"]

CANDIDATES: dict[str, dict[str, list[dict[str, Any]]]] = {
    # The toy pipeline has no incremental model, so only `var`.
    "toy": {
        "var": [
            {"model": "stg_orders", "var": "valid_order_statuses", "value": ["placed"]},
            {"model": "stg_orders", "var": "valid_order_statuses", "value": ["returned"]},
        ],
    },
    "shop": {
        "watermark": [
            {"model": "fct_payments", "value": "2026-03-03"},
            {"model": "fct_payments", "value": "2026-04-01"},
        ],
        "var": [
            {"model": "stg_orders", "var": "valid_order_statuses",
             "value": ["placed", "returned"]},
            {"model": "stg_orders", "var": "valid_order_statuses",
             "value": ["shipped", "returned"]},
        ],
    },
    "rides": {
        "watermark": [
            {"model": "fct_trip_log", "value": "2026-03-03"},
            {"model": "fct_trip_log", "value": "2026-03-09"},
        ],
        "var": [
            {"model": "stg_trips", "var": "valid_trip_statuses",
             "value": ["cancelled", "no_show"]},
            {"model": "stg_trips", "var": "min_trip_distance_km", "value": 25},
        ],
    },
    "saas": {
        "watermark": [
            {"model": "fct_events_daily", "value": "2026-03-03"},
            {"model": "fct_events_daily", "value": "2026-04-02"},
        ],
        "var": [
            {"model": "stg_events", "var": "tracked_event_types", "value": ["login"]},
            {"model": "stg_events", "var": "tracked_event_types",
             "value": ["api_call", "export"]},
        ],
    },
}


def _project(ws: Workspace) -> dict[str, Any]:
    return yaml.safe_load((ws.project_dir / "dbt_project.yml").read_text())


def _change(ws: Workspace, rng: np.random.Generator, message: str) -> ChangeEntry:
    key = f"{ws.root.name}/config/{message}"
    return ChangeEntry(
        change_id="chg-" + hashlib.sha1(key.encode()).hexdigest()[:6],
        timestamp=ts(1, int(rng.integers(9, 18)), int(rng.integers(0, 60))),
        author=AUTHORS[int(rng.integers(0, len(AUTHORS)))],
        message=message,
        kind="dbt_var",
        files=["dbt_project.yml"],
    )


def _fmt(value: Any) -> str:
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value)


def inject(ws: Workspace, params: dict[str, Any], rng: np.random.Generator) -> FaultPlan:
    cfg = _project(ws)
    pipeline = cfg["name"]
    model = params["model"]
    root = f"model.{pipeline}.{model}"
    mode = params["mode"]

    if mode == "watermark":
        value = params["value"]
        msg = (f"chore: pin incremental_watermark to {value} to avoid reprocessing "
               f"during the {model} backfill")
        return FaultPlan(
            fault_type="stale_incremental",
            root_cause_component=root,
            description=(f"The dbt var incremental_watermark was pinned to {value}, so the "
                         f"incremental model {model} filtered out every day-2 row and loaded "
                         "nothing new."),
            reference_fix={
                "kind": "config", "var": "incremental_watermark", "action": "unset",
                "description": ("remove the incremental_watermark override so the model "
                                "falls back to logical_date"),
            },
            var_overrides={"incremental_watermark": value},
            change_entries=[_change(ws, rng, msg)],
        )

    if mode == "var":
        var, value = params["var"], params["value"]
        old = (cfg.get("vars") or {}).get(var)
        if old is None:
            raise ValueError(f"config_fault: var {var!r} not declared in dbt_project.yml")
        msg = f"config: set {var} to [{_fmt(value)}]" if isinstance(value, list) else \
            f"config: raise {var} to {value}"
        return FaultPlan(
            fault_type="config_error",
            root_cause_component=root,
            description=(f"The dbt var {var} was changed from {_fmt(old)!r} to "
                         f"{_fmt(value)!r}, so {model}, which filters on it, dropped most "
                         "day-2 rows and downstream marts lost volume."),
            reference_fix={
                "kind": "config", "var": var, "value": old,
                "description": f"restore {var} to its previous value",
            },
            var_overrides={var: value},
            change_entries=[_change(ws, rng, msg)],
        )

    raise ValueError(f"config_fault: unknown mode {mode!r}")
