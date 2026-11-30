"""Plain data-loading and graph-building helpers for the Streamlit viewer (§5.10).

Nothing here imports streamlit, so every function is easy to test on its own.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pandas as pd

from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import ClosureReport, RunTrace, Workspace

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "tests" / "fixtures"

ENV_RESULTS_DIR = "LINEAGE_LENS_RESULTS_DIR"
ENV_SCORES = "LINEAGE_LENS_SCORES"
ENV_WORKSPACE = "LINEAGE_LENS_WORKSPACE"


def default_paths() -> dict[str, str]:
    """Results dir, scores.csv and workspace dir: env vars first, then the fixtures."""
    return {
        "results_dir": os.environ.get(ENV_RESULTS_DIR, str(FIXTURES)),
        "scores": os.environ.get(ENV_SCORES, str(FIXTURES / "sample_scores.csv")),
        "workspace": os.environ.get(ENV_WORKSPACE, str(FIXTURES / "toy_incident" / "workspace")),
    }


# ---------------------------------------------------------------------------
# Run traces
# ---------------------------------------------------------------------------


def list_runs(results_dir: str | Path) -> list[Path]:
    """All JSON files under results_dir that parse as a RunTrace (sorted)."""
    root = Path(results_dir)
    if not root.is_dir():
        return []
    out = []
    for p in sorted(root.rglob("*.json")):
        try:
            RunTrace.model_validate_json(p.read_text())
        except Exception:  # noqa: BLE001 - other JSON files (manifests, alerts) are skipped
            continue
        out.append(p)
    return out


def load_run(path: str | Path) -> RunTrace:
    return RunTrace.model_validate_json(Path(path).read_text())


def cited_ids(trace: RunTrace) -> set[str]:
    d = trace.diagnosis
    return {e.evidence_id for e in d.evidence} | {r.evidence_id for r in d.alternatives_ruled_out}


def ledger_rows(trace: RunTrace) -> list[dict[str, Any]]:
    """One row per ledger item; `cited` marks ids referenced by the diagnosis."""
    claims = {e.evidence_id: e.claim for e in trace.diagnosis.evidence}
    ruled = {r.evidence_id: r.component for r in trace.diagnosis.alternatives_ruled_out}
    rows = []
    for item in trace.ledger:
        rows.append({
            "evidence_id": item.evidence_id,
            "cited": item.evidence_id in claims or item.evidence_id in ruled,
            "tool": item.tool,
            "ok": item.ok,
            "target_nodes": ", ".join(item.target_nodes),
            "observation": item.observation,
            "claim": claims.get(item.evidence_id, ""),
            "rules_out": ruled.get(item.evidence_id, ""),
        })
    return rows


def step_rows(trace: RunTrace) -> list[dict[str, Any]]:
    """A flat view of each step: thought, action, args, observation, error, critic."""
    rows = []
    for s in trace.steps:
        action, args = None, None
        if s.planner is not None:
            a = s.planner.action
            if hasattr(a, "tool"):
                action, args = a.tool, a.args
            else:
                action = "finalize"
        rows.append({
            "index": s.index,
            "thought": s.planner.thought if s.planner else None,
            "action": action,
            "args": args,
            "observation": s.tool_result.observation if s.tool_result else None,
            "evidence_id": s.tool_result.evidence_id if s.tool_result else None,
            "ok": s.tool_result.ok if s.tool_result else None,
            "critic": s.critic,
            "error": s.error,
        })
    return rows


def last_closure(trace: RunTrace) -> ClosureReport | None:
    for s in reversed(trace.steps):
        if s.critic is not None:
            return s.critic
    return None


def abstention_reason(trace: RunTrace) -> str | None:
    """The reason text when the diagnosis abstained (or the run errored), else None."""
    if trace.diagnosis.abstain:
        return trace.diagnosis.recommended_next_action or trace.error or "abstained"
    return None


# ---------------------------------------------------------------------------
# Lineage subgraph
# ---------------------------------------------------------------------------


def resolve_workspace(workspace_dir: str | Path, incident_id: str) -> Path:
    """A workspaces/ root holds one folder per incident; otherwise use the dir as given."""
    p = Path(workspace_dir)
    return p / incident_id if (p / incident_id / "observable").exists() else p


def load_graph(workspace_dir: str | Path, incident_id: str | None = None) -> LineageGraph | None:
    if incident_id is not None:
        workspace_dir = resolve_workspace(workspace_dir, incident_id)
    ws = Workspace(Path(workspace_dir))
    if not ws.manifest_path.exists():
        return None
    return LineageGraph.from_manifest(ws.manifest_path, ws.lineage_extras_path)


def _q(s: str) -> str:
    """Quote a DOT id/attribute. Backslashes are kept so label escapes like \\n still work."""
    return '"' + s.replace('"', '\\"') + '"'


def lineage_dot(graph: LineageGraph, trace: RunTrace, radius: int = 1) -> str:
    """Graphviz DOT for the subgraph around the causal path; path nodes/edges highlighted."""
    d = trace.diagnosis
    path = [n for n in d.causal_path if n in graph]
    focus = list(dict.fromkeys(path + [trace.alert.failing_node]))
    if d.root_cause_component:
        focus.append(d.root_cause_component)
    sub = graph.subgraph(focus, radius=radius)
    on_path = set(path)
    path_edges = set(zip(path, path[1:], strict=False))
    nodes = {n["node_id"]: n for n in sub["nodes"] if n["type"] != "test"}

    lines = ["digraph lineage {", "  rankdir=LR;", '  node [shape=box, style="rounded,filled", fontsize=10];']
    for nid, n in nodes.items():
        attrs = {"label": f"{n['name']}\\n({n['type']})", "fillcolor": "#f2f2f2", "color": "#999999"}
        if nid in on_path:
            attrs.update(fillcolor="#ffd9a8", color="#d9480f", penwidth="2")
        if nid == d.root_cause_component:
            attrs.update(fillcolor="#ff8787", color="#c92a2a", penwidth="3")
        if nid == trace.alert.failing_node:
            attrs["peripheries"] = "2"
        attr_s = ", ".join(f"{k}={_q(v)}" for k, v in attrs.items())
        lines.append(f"  {_q(nid)} [{attr_s}];")
    for e in sub["edges"]:
        if e["src"] not in nodes or e["dst"] not in nodes:
            continue
        if (e["src"], e["dst"]) in path_edges:
            style = 'color="#d9480f", penwidth=2.5'
        else:
            style = 'color="#bbbbbb"'
        lines.append(f"  {_q(e['src'])} -> {_q(e['dst'])} [{style}];")
    lines.append("}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Scores (§7)
# ---------------------------------------------------------------------------

_BOOL_COLS = ["joint_correct", "component_correct", "fault_correct", "abstained",
              "closure_passed", "injected"]


def load_scores(path: str | Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    for c in _BOOL_COLS:
        if c in df:
            df[c] = df[c].astype(str).str.lower().isin(["true", "1"])
    return df


def ablation_table(df: pd.DataFrame) -> pd.DataFrame:
    """Per (config, model): joint accuracy, evidence precision, path F1, closure, coverage, cost."""
    rows = []
    for (config, model), g in df.groupby(["config", "model"], sort=True):
        answered = g[~g["abstained"]]
        rows.append({
            "config": config,
            "model": model,
            "n_runs": len(g),
            "joint_accuracy": g["joint_correct"].mean(),
            "evidence_precision": g["evidence_precision"].mean(),  # NaN (no citations) skipped
            "causal_path_f1": g["causal_path_f1"].mean(),
            "closure_rate": answered["closure_passed"].mean() if len(answered) else float("nan"),
            "coverage": 1 - g["abstained"].mean(),
            "mean_cost_usd": g["cost_usd"].mean(),
        })
    return pd.DataFrame(rows)


def per_fault_accuracy(df: pd.DataFrame) -> pd.DataFrame:
    """Joint accuracy pivot: rows = gold fault type, columns = config/model."""
    d = df.assign(series=df["config"] + " / " + df["model"])
    return d.pivot_table(index="gold_fault_type", columns="series",
                         values="joint_correct", aggfunc="mean").fillna(0.0)


def accuracy_coverage(df: pd.DataFrame) -> pd.DataFrame:
    """Selective accuracy curve per config/model, ranking answered runs by confidence."""
    rows = []
    for (config, model), g in df.groupby(["config", "model"], sort=True):
        n = len(g)
        answered = g[~g["abstained"]].sort_values("confidence", ascending=False)
        correct = 0
        for k, ok in enumerate(answered["joint_correct"], start=1):
            correct += int(ok)
            rows.append({"series": f"{config} / {model}", "coverage": k / n,
                         "accuracy": correct / k})
    return pd.DataFrame(rows, columns=["series", "coverage", "accuracy"])


def cost_latency_table(df: pd.DataFrame) -> pd.DataFrame:
    return (
        df.groupby(["config", "model"], sort=True)
        .agg(n_runs=("run_uid", "count"),
             mean_input_tokens=("input_tokens", "mean"),
             mean_output_tokens=("output_tokens", "mean"),
             mean_cost_usd=("cost_usd", "mean"),
             total_cost_usd=("cost_usd", "sum"),
             mean_wall_s=("wall_s", "mean"),
             mean_tool_calls=("n_tool_calls", "mean"))
        .reset_index()
    )
