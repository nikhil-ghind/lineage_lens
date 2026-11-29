"""Oracle and Random diagnosers, used only to test the scorer (§5.7).

Neither calls an LLM or the real tools. The oracle reads gold (which real diagnosers
must never do) and builds a small synthetic ledger so its diagnosis also passes the
closure critic.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lineage_lens.eval.loading import load_gold, load_graph, load_spec
from lineage_lens.schemas import (
    FAULT_TYPES,
    Alert,
    Diagnosis,
    EvidenceItem,
    LLMClient,
    RuledOut,
    RunTrace,
    ToolResult,
    Usage,
    Workspace,
    make_evidence_id,
)


def _incident_id(alert: Alert) -> str:
    return alert.run_id.rsplit("-day", 1)[0]


def _result(tool: str, args: dict[str, Any], targets: list[str]) -> ToolResult:
    data = {"synthetic": True, "targets": targets}
    return ToolResult(
        evidence_id=make_evidence_id(tool, args, data), tool=tool, args=args, ok=True,
        data=data, observation=f"synthetic {tool} result", target_nodes=targets,
    )


def _trace(name: str, incident_id: str, alert: Alert, diagnosis: Diagnosis,
           ledger: list[ToolResult], model: str, suffix: str = "") -> RunTrace:
    return RunTrace(
        run_uid=f"{name}-{incident_id}{suffix}-r0", incident_id=incident_id, config=name,
        model=model, git_commit="unknown", started_at=datetime.now(UTC), alert=alert,
        steps=[], ledger=ledger, diagnosis=diagnosis, usage=Usage(),
    )


class OracleDiagnoser:
    """Returns the gold diagnosis. incidents_root follows the path rule in eval/loading.py."""

    name = "oracle"

    def __init__(self, incidents_root: Path):
        self.incidents_root = Path(incidents_root)

    def _incident_dir(self, workspace: Workspace, alert: Alert) -> Path:
        iid = _incident_id(alert)
        for cand in (self.incidents_root / iid, self.incidents_root / workspace.root.name,
                     self.incidents_root):
            if (cand / "gold.yaml").exists() and load_spec(cand).incident_id == iid:
                return cand
        raise FileNotFoundError(f"no gold for {iid} under {self.incidents_root}")

    def diagnose(self, workspace: Workspace, alert: Alert, llm: LLMClient | None = None) -> RunTrace:
        inc = self._incident_dir(workspace, alert)
        gold, spec = load_gold(inc), load_spec(inc)
        graph = load_graph(workspace)
        alt = next(
            n for n in graph.nodes
            if graph.node(n).type != "test" and n not in gold.causal_path
        )
        symptom = _result("get_failed_run", {"run_id": alert.run_id}, [alert.failing_node])
        cause = _result("query_lineage", {"node": alert.failing_node, "direction": "up"},
                        list(gold.causal_path))
        ruled = _result("run_readonly_sql", {"table": alt}, [alt])
        diagnosis = Diagnosis(
            root_cause_component=gold.root_cause_component, fault_type=gold.fault_type,
            causal_path=list(gold.causal_path), blast_radius=list(gold.blast_radius),
            evidence=[
                EvidenceItem(claim="symptom", evidence_id=symptom.evidence_id, tool=symptom.tool),
                EvidenceItem(claim="cause", evidence_id=cause.evidence_id, tool=cause.tool),
            ],
            alternatives_ruled_out=[
                RuledOut(component=alt, reason="oracle", evidence_id=ruled.evidence_id)
            ],
            recommended_next_action=str(gold.reference_fix.get("description", "apply fix")),
            confidence=1.0, abstain=False,
        )
        return _trace(self.name, spec.incident_id, alert, diagnosis,
                      [symptom, cause, ruled], model="oracle")


class RandomDiagnoser:
    """Picks a random non-test node as the root and a random fault type."""

    name = "random"

    def __init__(self, seed: int = 0):
        self.seed = seed
        self._rng = random.Random(seed)

    def diagnose(self, workspace: Workspace, alert: Alert, llm: LLMClient | None = None) -> RunTrace:
        graph = load_graph(workspace)
        candidates = [n for n in graph.nodes if graph.node(n).type != "test"]
        root = self._rng.choice(candidates)
        fault = self._rng.choice(FAULT_TYPES)
        path = [root] if root == alert.failing_node else [root, alert.failing_node]
        diagnosis = Diagnosis(
            root_cause_component=root, fault_type=fault, causal_path=path,  # type: ignore[arg-type]
            blast_radius=graph.blast_radius(root), evidence=[], alternatives_ruled_out=[],
            recommended_next_action="random guess", confidence=self._rng.random(),
            abstain=False,
        )
        return _trace(self.name, _incident_id(alert), alert, diagnosis, [],
                      model="random", suffix=f"-s{self.seed}")
