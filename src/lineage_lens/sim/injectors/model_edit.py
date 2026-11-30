"""model_edit injector: a code change to a dbt model on day 2 (BUILD_PLAN.md §3.3).

Modes
- ``join_type`` (incorrect_join_type): a ``left join`` becomes an ``inner join`` at a spot
  where many day-2 left-side rows have no match, so a mart's row_count monitor drops.
  params: {"model": <model name>, "join": <exact "left join ..." text in the model>}
- ``break_upstream`` (upstream_dependency_failure): an intermediate model is materialized
  as a table and gets a new column whose cast fails at runtime, so dbt skips everything downstream. The
  alert is the freshness of ``exposure`` (``alert_node_override``).
  params: {"model", "expr": failing SQL expression, "column": its alias, "exposure"}

Root cause = the edited model (workspace_format.md §8). Every plan carries one FilePatch
and one ``model_sql`` ChangeEntry whose message reads like an ordinary commit.
"""

from __future__ import annotations

import hashlib
from typing import Any

import numpy as np
import yaml

from lineage_lens.schemas import ChangeEntry, FaultPlan, FilePatch, Workspace
from lineage_lens.sim.common import ts

AUTHORS = ("priya@example.com", "marco@example.com", "jules@example.com", "kim@example.com")

JOIN_MESSAGES = (
    "{model}: tidy up joins and drop redundant null handling",
    "{model}: simplify join logic for readability",
    "refactor {model}: make join semantics explicit",
)
BREAK_MESSAGES = (
    "{model}: materialize as table and add {column} for BI filtering",
    "{model}: persist as a table (dashboard latency); expose {column}",
    "add {column} to {model} and materialize it as a table",
)


def pipeline_name(ws: Workspace) -> str:
    return yaml.safe_load((ws.project_dir / "dbt_project.yml").read_text())["name"]


def model_path(ws: Workspace, model: str) -> str:
    """Project-relative path of `<model>.sql`."""
    hits = sorted((ws.project_dir / "models").rglob(f"{model}.sql"))
    if len(hits) != 1:
        raise ValueError(f"expected one {model}.sql under models/, found {len(hits)}")
    return hits[0].relative_to(ws.project_dir).as_posix()


def _change(ws: Workspace, path: str, message: str, rng: np.random.Generator) -> ChangeEntry:
    digest = hashlib.sha1(f"{ws.root.name}/{path}/{message}".encode()).hexdigest()[:6]
    return ChangeEntry(
        change_id=f"chg-{digest}",
        timestamp=ts(1, int(rng.integers(9, 18)), int(rng.integers(0, 60))),
        author=AUTHORS[int(rng.integers(0, len(AUTHORS)))],
        message=message,
        kind="model_sql",
        files=[path],
    )


def _join_type(ws: Workspace, p: dict[str, Any], rng: np.random.Generator) -> FaultPlan:
    pipe, model, find = pipeline_name(ws), p["model"], p["join"]
    path = model_path(ws, model)
    text = (ws.project_dir / path).read_text()
    if not find.startswith("left join ") or text.count(find) != 1:
        raise ValueError(f"join_type: {find!r} must occur once in {path} and start with 'left join'")
    replace = "inner join " + find[len("left join "):]
    msg = JOIN_MESSAGES[int(rng.integers(0, len(JOIN_MESSAGES)))].format(model=model)
    return FaultPlan(
        fault_type="incorrect_join_type",
        root_cause_component=f"model.{pipe}.{model}",
        description=(f"A change to {path} turned `{find}` into `{replace}`. Day-2 rows with no "
                     f"match on the right side are now dropped, so downstream row counts fall."),
        reference_fix={"kind": "file_patch", "path": path, "find": replace, "replace": find},
        file_patches=[FilePatch(path=path, find=find, replace=replace)],
        change_entries=[_change(ws, path, msg, rng)],
    )


def _break_upstream(ws: Workspace, p: dict[str, Any], rng: np.random.Generator) -> FaultPlan:
    pipe, model = pipeline_name(ws), p["model"]
    path = model_path(ws, model)
    text = (ws.project_dir / path).read_text()
    # find = the opening "select" plus the first column line (FilePatch replaces every
    # occurrence, so it must be unique in the file).
    find = "".join(text.splitlines(keepends=True)[:2])
    if not find.startswith("select\n") or text.count(find) != 1:
        raise ValueError(f"break_upstream: {path} must start with a unique 'select' line")
    # The model is a view; DuckDB would prune an unused column from a view, so the change
    # also materializes it as a table, which makes the failing cast actually execute.
    head = "{{ config(materialized='table') }}\n\n"
    new = head + "select\n" + f"    {p['expr']} as {p['column']},\n" + find[len("select\n"):]
    exposure = f"exposure.{pipe}.{p['exposure']}"
    msg = BREAK_MESSAGES[int(rng.integers(0, len(BREAK_MESSAGES)))].format(
        model=model, column=p["column"])
    return FaultPlan(
        fault_type="upstream_dependency_failure",
        root_cause_component=f"model.{pipe}.{model}",
        description=(f"A change to {path} materialized {model} as a table and added "
                     f"`{p['expr']} as {p['column']}`. The cast fails at runtime on day 2, "
                     f"so {model} errors, dbt skips its downstream models, and "
                     f"{p['exposure']} is not refreshed."),
        reference_fix={"kind": "file_patch", "path": path, "find": new, "replace": find},
        file_patches=[FilePatch(path=path, find=find, replace=new)],
        change_entries=[_change(ws, path, msg, rng)],
        alert_node_override=exposure,
    )


def inject(ws: Workspace, params: dict[str, Any], rng: np.random.Generator) -> FaultPlan:
    mode = params["mode"]
    if mode == "join_type":
        return _join_type(ws, params, rng)
    if mode == "break_upstream":
        return _break_upstream(ws, params, rng)
    raise ValueError(f"model_edit: unknown mode {mode!r}")


def _j(model: str, join: str) -> dict[str, Any]:
    return {"model": model, "join": join}


def _b(model: str, expr: str, column: str, exposure: str) -> dict[str, Any]:
    return {"model": model, "expr": expr, "column": column, "exposure": exposure}


# Hand-checked: each produces an alert downstream of the root, and day 2 re-run without
# the plan is clean. saas has no join_type candidate: every left join there either matches
# on (almost) every row or feeds no row_count-monitored model.
CANDIDATES: dict[str, dict[str, list[dict[str, Any]]]] = {
    "toy": {
        "join_type": [_j("fct_orders", "left join payments as p on o.order_id = p.order_id")],
        "break_upstream": [
            _b("stg_orders", "cast(status as integer)", "status_code", "orders_dashboard"),
            _b("stg_customers", "cast(name as integer)", "customer_number", "orders_dashboard"),
        ],
    },
    "shop": {
        "join_type": [_j("int_orders_enriched",
                         "left join {{ ref('int_order_payments') }} as op on o.order_id = op.order_id")],
        "break_upstream": [
            _b("int_orders_enriched", "cast(o.status as integer)", "status_code",
               "revenue_dashboard"),
            _b("int_orders_enriched", "cast(p.category as integer)", "category_code",
               "customer_dashboard"),
            _b("int_order_payments", "max(cast(method as integer))", "method_code",
               "revenue_dashboard"),
        ],
    },
    "rides": {
        "join_type": [_j("int_trips_enriched",
                         "left join {{ ref('int_trip_fares') }} as f on t.trip_id = f.trip_id")],
        "break_upstream": [
            _b("int_trips_enriched", "cast(t.trip_status as integer)", "status_code",
               "ops_dashboard"),
            _b("int_trips_enriched", "cast(t.trip_status as integer)", "status_code",
               "driver_payouts_report"),
            _b("int_trip_fares", "max(cast(payment_type as integer))", "payment_type_code",
               "ops_dashboard"),
        ],
    },
    "saas": {
        "break_upstream": [
            _b("int_invoices_with_plan", "cast(i.invoice_status as integer)", "status_code",
               "revenue_dashboard"),
            _b("int_invoices_with_plan", "cast(s.plan as integer)", "plan_code",
               "customer_success_dashboard"),
            _b("int_account_usage", "max(cast(event_type as integer))", "event_type_code",
               "customer_success_dashboard"),
        ],
    },
}

__all__ = ["CANDIDATES", "inject", "model_path", "pipeline_name"]
