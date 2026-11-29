"""Custom monitors: source freshness, model row_count, exposure freshness (workspace_format.md §6)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb

from lineage_lens.schemas import MonitorResult, NodeResult, PipelineSpec
from lineage_lens.sim.common import DAYS, ts

FRESHNESS_HOURS = 24.0
ROW_COUNT_CHANGE = 0.30


def monitor_date_column(node: dict[str, Any]) -> str | None:
    for meta in (node.get("meta"), (node.get("config") or {}).get("meta")):
        col = ((meta or {}).get("ll_monitor") or {}).get("date_column")
        if col:
            return col
    return None


def source_freshness(con: duckdb.DuckDBPyConnection, spec: PipelineSpec, day: int) -> list[MonitorResult]:
    at = ts(day, 6, 30).replace(tzinfo=None)
    out = []
    for t in spec.raw_tables:
        try:
            newest = con.execute(f"select max(_loaded_at) from raw.{t.name}").fetchone()[0]
        except duckdb.Error:
            newest = None
        if newest is None:
            hours, desc = 48.0, f"raw.{t.name} has never been loaded"
        else:
            hours = round((at - newest).total_seconds() / 3600, 2)
            desc = f"raw.{t.name} last loaded {hours:.1f}h ago"
        out.append(MonitorResult(
            monitor="freshness", node_id=f"source.{spec.name}.raw.{t.name}",
            passed=hours <= FRESHNESS_HOURS, value=hours, threshold=FRESHNESS_HOURS, message=desc,
        ))
    return out


def row_counts(
    con: duckdb.DuckDBPyConnection, manifest: dict[str, Any], day: int,
    day1_values: dict[str, float] | None,
) -> list[MonitorResult]:
    date = DAYS[day]
    out = []
    for uid in sorted(manifest.get("nodes", {})):
        node = manifest["nodes"][uid]
        col = monitor_date_column(node)
        if node.get("resource_type") != "model" or not col:
            continue
        schema = node.get("schema") or "main"
        try:
            n = con.execute(
                f'select count(*) from "{schema}"."{node.get("alias") or node["name"]}" '
                f'where "{col}" = ?', [date]
            ).fetchone()[0]
        except (duckdb.Error, KeyError):
            n = 0
        if day == 1 or day1_values is None:
            passed, base, change = True, n, 0.0
        else:
            base = day1_values.get(uid, n)
            change = abs(n - base) / max(base, 1)
            passed = change <= ROW_COUNT_CHANGE
        out.append(MonitorResult(
            monitor="row_count", node_id=uid, passed=passed, value=float(n),
            threshold=ROW_COUNT_CHANGE,
            message=(f"{node['name']} has {n} rows for {date} "
                     f"(day-1: {int(base)}, change {change:.0%})"),
        ))
    return out


def exposure_freshness(
    manifest: dict[str, Any], nodes: list[NodeResult], day: int,
    prev_ok: dict[str, bool] | None,
) -> list[MonitorResult]:
    """An exposure is fresh if all its parent models succeeded today.

    value = hours since the exposure's data was last refreshed (dbt start, 06:00Z):
    0.5 if refreshed today, 24.5 if only yesterday, 48.5 if never.
    """
    status = {n.node_id: n.status for n in nodes}
    out = []
    for uid in sorted(manifest.get("exposures", {})):
        exp = manifest["exposures"][uid]
        parents = [p for p in exp.get("depends_on", {}).get("nodes", []) if p.startswith("model.")]
        bad = [p for p in parents if status.get(p) != "success"]
        if not bad:
            hours = 0.5
        elif day > 1 and (prev_ok or {}).get(uid):
            hours = 24.5
        else:
            hours = 48.5
        if bad:
            msg = (f"{exp['name']} is stale: last refreshed {hours:.1f}h ago; "
                   f"{len(bad)} of {len(parents)} parent models did not build today")
        else:
            msg = f"{exp['name']} refreshed {hours:.1f}h ago"
        out.append(MonitorResult(
            monitor="freshness", node_id=uid, passed=hours <= FRESHNESS_HOURS, value=hours,
            threshold=FRESHNESS_HOURS, message=msg,
        ))
    return out


def run_monitors(
    db: Path, spec: PipelineSpec, manifest: dict[str, Any], nodes: list[NodeResult], day: int,
    day1_row_counts: dict[str, float] | None = None,
    prev_exposure_ok: dict[str, bool] | None = None,
) -> list[MonitorResult]:
    con = duckdb.connect(str(db), read_only=True)
    try:
        res = source_freshness(con, spec, day) + row_counts(con, manifest, day, day1_row_counts)
    finally:
        con.close()
    return res + exposure_freshness(manifest, nodes, day, prev_exposure_ok)
