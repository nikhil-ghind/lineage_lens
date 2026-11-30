"""Closure critic: rule checks over the evidence ledger and lineage graph (§5.8, A14).

No LLM call. Each of the five conditions is a pure function of the draft diagnosis,
the ledger, the graph and the alert.
"""

from __future__ import annotations

from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import Alert, ClosureReport, Diagnosis, ToolResult

CONDITIONS = ("c1", "c2", "c3", "c4", "c5")
SYMPTOM_TOOLS = frozenset({"get_failed_run", "search_task_logs", "run_readonly_sql"})


def _targets(ledger: list[ToolResult], nodes: set[str]) -> bool:
    return any(nodes.intersection(r.target_nodes) for r in ledger)


def check_closure(
    draft: Diagnosis, ledger: list[ToolResult], graph: LineageGraph, alert: Alert
) -> ClosureReport:
    """Check conditions c1..c5. An abstaining draft passes trivially (the caller records
    it as an abstention)."""
    if draft.abstain:
        return ClosureReport(conditions={c: True for c in CONDITIONS}, missing=[], passed=True)

    ids = {r.evidence_id for r in ledger}
    root = draft.root_cause_component
    path = draft.causal_path

    # c1 symptom confirmed
    c1 = any(
        r.ok and r.tool in SYMPTOM_TOOLS and alert.failing_node in r.target_nodes
        for r in ledger
    )
    # c2 candidate identified
    c2 = root is not None and root in graph and _targets(ledger, {root})
    # c3 causal link
    c3 = (
        graph.is_path(path)
        and path[0] == root
        and path[-1] == alert.failing_node
        and _targets(ledger, set(path))
    )
    # c4 alternative tested
    c4 = any(
        alt.component != root and alt.evidence_id in ids for alt in draft.alternatives_ruled_out
    )
    # c5 claims grounded
    c5 = all(bool(e.evidence_id) and e.evidence_id in ids for e in draft.evidence)

    conditions = {"c1": c1, "c2": c2, "c3": c3, "c4": c4, "c5": c5}
    missing = [c for c in CONDITIONS if not conditions[c]]
    return ClosureReport(conditions=conditions, missing=missing, passed=not missing)
