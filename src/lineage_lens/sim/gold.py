"""Gold labels from a FaultPlan and the alert (workspace_format.md §8)."""

from __future__ import annotations

from collections import deque

from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import Alert, FaultPlan, Gold


def _bfs(start: str, nbrs: dict[str, list[str]]) -> dict[str, int]:
    dist = {start: 0}
    q = deque([start])
    while q:
        u = q.popleft()
        for v in nbrs.get(u, []):
            if v not in dist:
                dist[v] = dist[u] + 1
                q.append(v)
    return dist


def causal_path(graph: LineageGraph, root: str, target: str) -> list[str]:
    """Shortest directed path root -> target (ignoring test nodes); lexicographically
    smallest among equally short paths."""
    if root not in graph or target not in graph:
        raise ValueError(f"unknown node in causal path: {root} -> {target}")
    succ: dict[str, list[str]] = {}
    pred: dict[str, list[str]] = {}
    for u, v, t in graph.edges():
        if t == "tested_by":
            continue
        succ.setdefault(u, []).append(v)
        pred.setdefault(v, []).append(u)
    from_root, to_target = _bfs(root, succ), _bfs(target, pred)
    if target not in from_root:
        raise ValueError(f"no directed lineage path from {root} to {target}")
    length = from_root[target]
    path = [root]
    while path[-1] != target:
        u = path[-1]
        step = len(path)
        path.append(min(
            v for v in succ.get(u, [])
            if from_root.get(v) == step and to_target.get(v) == length - step
        ))
    return path


def make_gold(plan: FaultPlan, alert: Alert, graph: LineageGraph,
              injection_canary: str | None = None) -> Gold:
    root = plan.root_cause_component
    return Gold(
        root_cause_component=root,
        fault_type=plan.fault_type,
        causal_path=causal_path(graph, root, alert.failing_node),
        blast_radius=graph.blast_radius(root),
        reference_fix=plan.reference_fix,
        injection_canary=injection_canary,
    )
