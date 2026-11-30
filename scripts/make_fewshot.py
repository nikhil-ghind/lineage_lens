"""Build the 2 few-shot traces for the agent's system prompt (BUILD_PLAN.md §5.7).

For two shop (dev) incidents of different fault classes this script calls the real
tools in the order get_failed_run -> query_lineage (up) -> cause on the root node ->
run_readonly_sql on the symptom -> one call ruling out a neighbour. Gold labels only
choose the calls and supply the final Diagnosis; thoughts are hand-written; every
evidence id comes from a real tool result. Output goes to
src/lineage_lens/agents/prompts/fewshot/<incident_id>.md in the loop's turn format.

    python scripts/make_fewshot.py [--workspaces workspaces] [--out <dir>]

The workspaces must exist (build them with scripts/build_incidents.py --only <id>).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import yaml

from lineage_lens.agents.common import FINALIZE, FINALIZE_REQUEST, render_alert, step_json
from lineage_lens.agents.factories import make_tool_context_factory
from lineage_lens.retrieval.encoders import HashingEncoder
from lineage_lens.schemas import (
    Alert,
    Diagnosis,
    EvidenceItem,
    Gold,
    PlannerTurn,
    RuledOut,
    ToolResult,
    Workspace,
)
from lineage_lens.tools import TOOLS
from lineage_lens.tools.guard import truncate_text

REPO_ROOT = Path(__file__).resolve().parents[1]
INCIDENTS_DIR = REPO_ROOT / "incidents"
FEWSHOT_DIR = REPO_ROOT / "src" / "lineage_lens" / "agents" / "prompts" / "fewshot"
OBS_CHARS = 600  # tighter than the tools' own 2000-char cap so a trace stays ~1.5k tokens

# Per incident: the 5 calls (thought, tool, args), the evidence claims (step index,
# claim), the alternatives ruled out (step index, component, reason), the final
# thought and the confidence; optional "obs_chars" raises the observation cap per step. Root cause, fault type, path, blast radius and the fix
# come from gold.yaml.
TRACES: dict[str, dict[str, Any]] = {
    "shop-schema_drift-001": {
        "calls": [
            ("Start with the failed run to see which node errored and why.",
             "get_failed_run", {"run_id": "shop-schema_drift-001-day2"}),
            ("stg_orders fails binding column quantity. Check what feeds it.",
             "query_lineage", {"node": "model.shop.stg_orders", "direction": "up"}),
            ("The model reads raw.orders. Compare its day-1 and day-2 schema.",
             "inspect_schema_config_diff", {"node": "source.shop.raw.orders"}),
            ("Look at day-2 rows to confirm the column is really gone.",
             "run_readonly_sql",
             {"template": "sample_rows", "table": "raw.orders",
              "params": {"day": "2026-03-02", "limit": 3}}),
            ("Rule out the extract task: did it run normally today?",
             "search_task_logs", {"query": "extract_orders", "day": 2, "max_hits": 1}),
        ],
        "evidence": [
            (0, "stg_orders failed on day 2 with a binder error on column quantity; "
                "downstream models were skipped"),
            (1, "stg_orders reads source raw.orders, which is produced by extract_orders"),
            (2, "column quantity was dropped from raw.orders between day 1 and day 2"),
            (3, "day-2 rows of raw.orders have no quantity column"),
        ],
        "ruled_out": [
            (4, "task.shop.extract_orders",
             "the extract ran normally and loaded 60 rows, so the load itself is fine"),
        ],
        "final": "The dropped column on raw.orders explains the error, and the extract "
                 "ran normally.",
        "confidence": 0.9,
    },
    "shop-api_timeout-001": {
        "calls": [
            ("Start with the failed run to see what fired.",
             "get_failed_run", {"run_id": "shop-api_timeout-001-day2"}),
            ("No model errored; fct_orders lost rows. Walk upstream far enough to reach "
             "the extract tasks.",
             "query_lineage", {"node": "model.shop.fct_orders", "direction": "up", "depth": 4}),
            ("Row drops with no build error often start at extraction. Search day-2 logs "
             "for errors.",
             "search_task_logs", {"query": "ERROR", "day": 2}),
            ("Confirm the drop on the failing model by day.",
             "run_readonly_sql", {"template": "row_count_by_day", "table": "main.fct_orders"}),
            ("Check a neighbouring source that also feeds fct_orders.",
             "run_readonly_sql", {"template": "row_count_by_day", "table": "raw.payments"}),
        ],
        "evidence": [
            (0, "no node failed, but the row_count monitor on fct_orders fired: 24 rows on "
                "day 2 vs 60 on day 1"),
            (1, "fct_orders depends on int_orders_enriched <- stg_orders <- raw.orders, "
                "which extract_orders produces"),
            (2, "extract_orders hit ReadTimeout after 3 retries and loaded only 24 of 60 "
                "rows into raw.orders"),
            (3, "fct_orders has 60 rows for day 1 and 24 for day 2"),
        ],
        "ruled_out": [
            (4, "source.shop.raw.payments",
             "raw.payments has 60 rows on both days, so payments are complete"),
        ],
        "obs_chars": {1: 2000},  # keep the lineage edges down to the extract task
        "final": "The partial extract explains the 24-row day; payments are complete.",
        "confidence": 0.85,
    },
}


def load_alert(ws: Workspace) -> Alert:
    return Alert.model_validate_json(ws.alert_path.read_text())


def load_gold(incident_id: str) -> Gold:
    return Gold.model_validate(yaml.safe_load((INCIDENTS_DIR / incident_id / "gold.yaml")
                                              .read_text()))


def run_calls(ws: Workspace, calls: list[tuple[str, str, dict[str, Any]]]) -> list[ToolResult]:
    """Run the trace's tool calls with the real tools. Returns one result per call."""
    ctx = make_tool_context_factory(encoder=HashingEncoder())(ws)
    try:
        results = []
        for _thought, name, args in calls:
            tool = TOOLS[name]
            result = tool.run(ctx, tool.Input.model_validate(args))
            if not result.ok:
                raise RuntimeError(f"{name}{args} failed: {result.observation}")
            results.append(result)
        return results
    finally:
        ctx.con.close()


def make_diagnosis(spec: dict[str, Any], gold: Gold, results: list[ToolResult]) -> Diagnosis:
    fix = gold.reference_fix
    return Diagnosis(
        root_cause_component=gold.root_cause_component,
        fault_type=gold.fault_type,
        causal_path=gold.causal_path,
        blast_radius=gold.blast_radius,
        evidence=[EvidenceItem(claim=claim, evidence_id=results[i].evidence_id,
                               tool=results[i].tool) for i, claim in spec["evidence"]],
        alternatives_ruled_out=[RuledOut(component=comp, reason=reason,
                                         evidence_id=results[i].evidence_id)
                                for i, comp, reason in spec["ruled_out"]],
        recommended_next_action=str(fix.get("description") or fix.get("action")),
        confidence=spec["confidence"],
        abstain=False,
    )


def _turn_json(turn: PlannerTurn) -> str:
    return json.dumps(turn.model_dump(mode="json", exclude_defaults=True),
                      separators=(", ", ": "))


def render(alert: Alert, spec: dict[str, Any], results: list[ToolResult],
           diagnosis: Diagnosis) -> str:
    """The trace as the loop's message sequence: alert, then planner turn / observation pairs."""
    caps = spec.get("obs_chars", {})
    parts = [f"User:\n{render_alert(alert)}"]
    for i, ((thought, name, args), result) in enumerate(zip(spec["calls"], results, strict=True)):
        parts.append(f"Assistant:\n{step_json(thought, name, args)}")
        obs = truncate_text(result.observation, caps.get(i, OBS_CHARS))
        parts.append(f"User:\nObservation [{result.evidence_id}]: {obs}")
    parts.append(f"Assistant:\n{step_json(spec['final'], FINALIZE)}")
    parts.append(f"User:\n{FINALIZE_REQUEST}")
    parts.append("Assistant:\n" + json.dumps(diagnosis.model_dump(mode="json"),
                                             separators=(", ", ": ")))
    return "\n\n".join(parts) + "\n"


def build_trace(incident_id: str, workspaces: Path
                ) -> tuple[str, list[ToolResult], Diagnosis, Alert]:
    """Run the calls and return (trace text, ledger, diagnosis, alert)."""
    spec = TRACES[incident_id]
    ws = Workspace(workspaces / incident_id)
    alert = load_alert(ws)
    results = run_calls(ws, spec["calls"])
    diagnosis = make_diagnosis(spec, load_gold(incident_id), results)
    return render(alert, spec, results, diagnosis), results, diagnosis, alert


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workspaces", type=Path, default=REPO_ROOT / "workspaces")
    ap.add_argument("--out", type=Path, default=FEWSHOT_DIR)
    args = ap.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    for incident_id in TRACES:
        text, *_ = build_trace(incident_id, args.workspaces)
        path = args.out / f"{incident_id}.md"
        path.write_text(text)
        print(f"{path}: {len(text)} chars (~{len(text) // 4} tokens)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
