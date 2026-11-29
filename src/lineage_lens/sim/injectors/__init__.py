"""Injector registry (lead-owned contract, v1.3).

Each injector module exports:
    inject(ws: Workspace, params: dict, rng: np.random.Generator) -> FaultPlan
    CANDIDATES: dict[PipelineName, dict[mode, list[params]]]
        Hand-checked parameter sets that produce a valid incident on that pipeline.
        Every params dict includes "mode". `build_incidents.py` enumerates these.

`MODES` maps (injector, mode) -> fault_type and is the single source of truth for
which fault class each mode produces (BUILD_PLAN.md §3.3).
"""

from __future__ import annotations

import importlib
from typing import Any

from lineage_lens.schemas import FaultType, Injector

MODES: dict[tuple[str, str], FaultType] = {
    ("schema_drift", "drop"): "schema_drift",
    ("schema_drift", "rename"): "schema_drift",
    ("schema_drift", "retype"): "numeric_type_change",
    ("data_corruption", "dup_batch"): "duplicate_delivery",
    ("data_corruption", "nulls"): "null_spike",
    ("data_corruption", "dup_dim_keys"): "join_fanout",
    ("model_edit", "join_type"): "incorrect_join_type",
    ("model_edit", "break_upstream"): "upstream_dependency_failure",
    ("extract_fault", "skip"): "late_partition",
    ("extract_fault", "malformed"): "broken_source_import",
    ("extract_fault", "403"): "permission_failure",
    ("extract_fault", "timeout"): "api_timeout",
    ("config_fault", "watermark"): "stale_incremental",
    ("config_fault", "var"): "config_error",
}

INJECTOR_NAMES = ("schema_drift", "data_corruption", "model_edit", "extract_fault", "config_fault")


def _module(name: str):
    return importlib.import_module(f"lineage_lens.sim.injectors.{name}")


def get_injector(name: str) -> Injector:
    return _module(name).inject


def candidates(pipeline: str) -> list[tuple[str, dict[str, Any], FaultType]]:
    """All (injector, params, fault_type) candidates for a pipeline, in a stable order."""
    out = []
    for name in INJECTOR_NAMES:
        try:
            mod = _module(name)
        except ModuleNotFoundError:
            continue
        for mode, plist in sorted(getattr(mod, "CANDIDATES", {}).get(pipeline, {}).items()):
            for params in plist:
                out.append((name, {"mode": mode, **params}, MODES[(name, mode)]))
    return out
