"""extract_fault injector: the fake extractor misbehaves for one raw table on day 2.

Modes (BUILD_PLAN.md §3.3)
- ``skip``      (late_partition): the day-2 partition is not loaded, no error -> freshness.
- ``malformed`` (broken_source_import): parse error, ``fraction_loaded`` of rows load
  (0 -> freshness; small -> row_count drop on a monitored mart).
- ``403``       (permission_failure): HTTP 403, 0 rows load -> freshness.
- ``timeout``   (api_timeout): ReadTimeouts, ``fraction_loaded`` of rows load -> row_count.

params: {"table": <raw table>, "fraction_loaded": float (malformed/timeout only)}
Root cause = the extract task ``task.<p>.extract_<table>`` (workspace_format.md §8).
No change entries: nothing in the project changed.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from lineage_lens.schemas import ExtractFault, FaultPlan, Workspace
from lineage_lens.sim.extract import task_id
from lineage_lens.sim.injectors.model_edit import pipeline_name

FAULT_TYPES = {
    "skip": "late_partition",
    "malformed": "broken_source_import",
    "403": "permission_failure",
    "timeout": "api_timeout",
}

_FIX_ACTION = {
    "skip": "backfill the missing day-2 partition once it lands, then re-run day 2",
    "malformed": "re-export a well-formed day-2 file from the source, reload it, then re-run day 2",
    "403": "restore the extract service account's read access, reload day 2, then re-run day 2",
    "timeout": "re-run the extract (raise the read timeout or page size) to load the full "
               "day-2 partition, then re-run day 2",
}


def _describe(mode: str, table: str, frac: float) -> str:
    if mode == "skip":
        return (f"The day-2 partition of {table} was not present at the source when the "
                f"extract ran, so raw.{table} received no rows for 2026-03-02 (no error logged).")
    if mode == "403":
        return (f"The extractor got HTTP 403 Forbidden reading {table} on day 2 (the service "
                f"account lost read access), so raw.{table} received no day-2 rows.")
    if mode == "malformed":
        return (f"The day-2 {table} source file was malformed; the extractor hit a parse error "
                f"and loaded only {frac:.0%} of the day-2 rows into raw.{table}.")
    return (f"The {table} extract hit repeated read timeouts on day 2 and loaded only "
            f"{frac:.0%} of the day-2 rows into raw.{table}.")


def inject(ws: Workspace, params: dict[str, Any], rng: np.random.Generator) -> FaultPlan:
    mode, table = params["mode"], params["table"]
    if mode not in FAULT_TYPES:
        raise ValueError(f"extract_fault: unknown mode {mode!r}")
    frac = float(params.get("fraction_loaded", 0.0)) if mode in ("malformed", "timeout") else 0.0
    if mode == "timeout" and not 0 < frac < 1:
        raise ValueError("timeout needs 0 < fraction_loaded < 1")
    task = task_id(pipeline_name(ws), table)
    return FaultPlan(
        fault_type=FAULT_TYPES[mode],
        root_cause_component=task,
        description=_describe(mode, table, frac),
        reference_fix={"kind": "data_patch", "task": task, "table": f"raw.{table}",
                       "action": _FIX_ACTION[mode]},
        extract_faults=[ExtractFault(table=table, mode=mode, fraction_loaded=frac)],
    )


def _t(table: str, frac: float | None = None) -> dict[str, Any]:
    return {"table": table} if frac is None else {"table": table, "fraction_loaded": frac}


# Hand-checked. skip / 403 / malformed(0.0) give a source freshness alert; timeout and
# malformed(>0) need a table that feeds a row_count-monitored model on its own date
# column, so the drop shows (toy: orders; shop: orders, payments; rides: trips;
# saas: invoices, events).
CANDIDATES: dict[str, dict[str, list[dict[str, Any]]]] = {
    "toy": {
        "skip": [_t("orders"), _t("payments")],
        "malformed": [_t("orders", 0.1), _t("customers", 0.0)],
        "403": [_t("payments"), _t("orders")],
        "timeout": [_t("orders", 0.4), _t("orders", 0.55)],
    },
    "shop": {
        "skip": [_t("orders"), _t("payments"), _t("customers")],
        "malformed": [_t("orders", 0.1), _t("payments", 0.0), _t("payments", 0.15)],
        "403": [_t("payments"), _t("products"), _t("orders")],
        "timeout": [_t("orders", 0.4), _t("payments", 0.5), _t("orders", 0.6)],
    },
    "rides": {
        "skip": [_t("trips"), _t("fares"), _t("drivers")],
        "malformed": [_t("trips", 0.1), _t("fares", 0.0)],
        "403": [_t("fares"), _t("trips"), _t("riders")],
        "timeout": [_t("trips", 0.4), _t("trips", 0.6)],
    },
    "saas": {
        # Not subscriptions: the relationships test on stg_invoices (not downstream of
        # raw.subscriptions) fails and wins the alert, so the incident is invalid.
        "skip": [_t("invoices"), _t("events")],
        "malformed": [_t("invoices", 0.1), _t("events", 0.0), _t("events", 0.2)],
        "403": [_t("events"), _t("accounts"), _t("invoices")],
        "timeout": [_t("invoices", 0.4), _t("events", 0.5), _t("invoices", 0.6)],
    },
}
