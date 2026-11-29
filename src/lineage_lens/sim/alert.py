"""Choose the day-2 alert (workspace_format.md §7)."""

from __future__ import annotations

from datetime import datetime

from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import Alert, RunRecord

SIGNAL_RANK = {"dbt_error": 0, "test_failure": 1, "freshness": 2, "row_count": 3}


def alert_candidates(
    run: RunRecord, node_times: dict[str, datetime] | None = None,
) -> list[tuple[str, str, str, datetime]]:
    """(failing_node, signal, message, timestamp) for every failure in `run`.

    `node_times` maps a dbt node id to the time of its failure log line; monitors use the
    monitor time (the run's finished_at). Missing times fall back to finished_at.
    """
    times = node_times or {}
    out = []
    for n in run.nodes:
        at = times.get(n.node_id, run.finished_at)
        if n.node_id.startswith("test."):
            if n.status in ("fail", "error"):
                name = n.node_id.split(".")[2]
                out.append((n.attached_node or n.node_id, "test_failure", f"{name}: {n.message}", at))
        elif n.status == "error":
            out.append((n.node_id, "dbt_error", n.message, at))
    for m in run.monitors:
        if not m.passed:
            out.append((m.node_id, m.monitor, m.message, run.finished_at))
    return out


def choose_alert(
    run: RunRecord, graph: LineageGraph, override: str | None = None,
    node_times: dict[str, datetime] | None = None,
) -> Alert | None:
    """First failing node in topological order; `override` (FaultPlan.alert_node_override) wins."""
    cands = alert_candidates(run, node_times)
    if not cands:
        return None
    order = {n: i for i, n in enumerate(graph.topological_order())}

    def key(c: tuple[str, str, str, datetime]) -> tuple[int, int, int]:
        return (0 if c[0] == override else 1, order.get(c[0], len(order)), SIGNAL_RANK[c[1]])

    node, signal, msg, at = min(cands, key=key)
    return Alert(run_id=run.run_id, failing_node=node, signal=signal, message=msg, timestamp=at)
