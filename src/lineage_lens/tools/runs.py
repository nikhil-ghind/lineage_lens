"""get_failed_run: per-node status, failures and monitors of one run record."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from lineage_lens.schemas import RunRecord, ToolContext
from lineage_lens.tools.base import BaseTool, ToolError, ToolInput
from lineage_lens.tools.guard import safe_path, sanitize


def load_runs(ctx: ToolContext) -> list[RunRecord]:
    runs_dir = safe_path(ctx.observable_dir, "runs")
    if not runs_dir.is_dir():
        return []
    return [
        RunRecord.model_validate_json(safe_path(ctx.observable_dir, f"runs/{p.name}").read_text())
        for p in sorted(runs_dir.glob("day*.json"))
    ]


class GetFailedRun(BaseTool):
    name = "get_failed_run"
    description = (
        "Load the run record for a run id (the alert's run_id, e.g. '<incident>-day2'). "
        "Returns the run status, every failing/erroring node with its message (tests include "
        "the node they are attached to), failed monitors, and per-node status and timings."
    )

    class Input(ToolInput):
        run_id: str = Field(min_length=1, description="run id, e.g. the alert's run_id")

    def _run(self, ctx: ToolContext, args: Input) -> tuple[Any, str, list[str]]:
        runs = load_runs(ctx)
        run = next((r for r in runs if r.run_id == args.run_id), None)
        if run is None:
            known = ", ".join(r.run_id for r in runs) or "none"
            raise ToolError(f"unknown run_id {args.run_id!r}; available runs: {known}")

        failing = [n for n in run.nodes if n.status in ("error", "fail", "warn")]
        skipped = [n.node_id for n in run.nodes if n.status == "skipped"]
        failed_monitors = [m for m in run.monitors if not m.passed]
        data = {
            "run_id": run.run_id, "day": run.day, "logical_date": run.logical_date,
            "status": run.status, "started_at": run.started_at, "finished_at": run.finished_at,
            "failing_nodes": [n.model_dump() for n in failing],
            "skipped_nodes": skipped,
            "failed_monitors": [m.model_dump() for m in failed_monitors],
            "nodes": [
                {"node_id": n.node_id, "status": n.status, "execution_time_s": n.execution_time_s,
                 "rows_affected": n.rows_affected, "attached_node": n.attached_node}
                for n in run.nodes
            ],
            "monitors": [m.model_dump() for m in run.monitors],
        }

        counts: dict[str, int] = {}
        for n in run.nodes:
            counts[n.status] = counts.get(n.status, 0) + 1
        lines = [
            f"Run {run.run_id} (day {run.day}, {run.logical_date}): status={run.status}; "
            f"{len(run.nodes)} nodes: "
            + ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
        ]
        if not failing:
            lines.append("No failing nodes.")
        for n in failing:
            on = f" (attached to {n.attached_node})" if n.attached_node else ""
            lines.append(f"- {n.status.upper()} {n.node_id}{on}: {sanitize(n.message)}")
        if skipped:
            lines.append(f"Skipped: {', '.join(skipped)}")
        if failed_monitors:
            for m in failed_monitors:
                lines.append(
                    f"- MONITOR {m.monitor} FAILED on {m.node_id}: value={m.value} "
                    f"threshold={m.threshold}: {sanitize(m.message)}"
                )
        else:
            lines.append(f"All {len(run.monitors)} monitors passed.")

        targets = [n.node_id for n in failing] + [n.attached_node for n in failing]
        targets += skipped + [m.node_id for m in failed_monitors]
        return data, "\n".join(lines), [t for t in targets if t]
