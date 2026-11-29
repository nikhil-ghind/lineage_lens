"""Single-shot baselines: alert-only (config 1) and RAG (configs 2-4) (§5.7, A10, §7).

One LLM call returning a Diagnosis via structured outputs; one retry if it fails to
parse. For RAG configs every retrieved chunk is a ledger item
(`evidence_id = chunk_id`, `tool = "retrieve"`, `target_nodes = chunk.nodes`).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any, Literal

from pydantic import ValidationError

from lineage_lens.agents.common import (
    Budgets,
    add_usage,
    default_graph_loader,
    diagnosis_schema,
    fill,
    git_commit,
    incident_id_from_alert,
    load_prompt,
    new_run_uid,
    now,
    render_alert,
    response_problem,
)
from lineage_lens.schemas import (
    Alert,
    Diagnosis,
    Hit,
    LLMClient,
    Retriever,
    RunTrace,
    Step,
    ToolResult,
    Usage,
    Workspace,
)

RAGMode = Literal["dense_rag", "hybrid_rag", "hybrid_lineage_rag"]
RetrieverFactory = Callable[[Workspace, Any], Retriever]   # (workspace, LineageGraph)

MAX_CHUNK_CHARS = 1500

_ALERT_ONLY_EVIDENCE = (
    "You have no evidence ids to cite, so leave `evidence` and "
    "`alternatives_ruled_out` empty."
)
_RAG_EVIDENCE = (
    "Each context chunk starts with its id in square brackets. Cite chunk ids as "
    "`evidence_id` in `evidence` and `alternatives_ruled_out` (use `\"retrieve\"` as the "
    "evidence `tool`). Never cite an id that is not in the context."
)


def single_shot_system(rag: bool) -> str:
    return fill(
        load_prompt("single_shot_system.md"),
        CONTEXT_DESC=" plus retrieved context chunks" if rag else "",
        DIAGNOSIS_SCHEMA=json.dumps(diagnosis_schema()),
        EVIDENCE_RULE=_RAG_EVIDENCE if rag else _ALERT_ONLY_EVIDENCE,
    )


def build_query(alert: Alert) -> str:
    return f"{alert.failing_node} {alert.signal} {alert.message}"


def hit_to_ledger(hit: Hit, query: str, k: int) -> ToolResult:
    c = hit.chunk
    return ToolResult(
        evidence_id=c.chunk_id, tool="retrieve", args={"query": query, "k": k}, ok=True,
        data=hit.model_dump(mode="json"), observation=c.text[:MAX_CHUNK_CHARS],
        target_nodes=list(c.nodes),
    )


def render_context(hits: list[Hit]) -> str:
    parts = []
    for h in hits:
        c = h.chunk
        nodes = ", ".join(c.nodes) or "global"
        parts.append(
            f"[{c.chunk_id}] source={c.source} nodes={nodes}\n"
            f"<untrusted>{c.text[:MAX_CHUNK_CHARS]}</untrusted>"
        )
    return "CONTEXT\n" + "\n\n".join(parts)


def single_shot(
    llm: LLMClient, system: str, user: str, usage: Usage, max_tokens: int
) -> tuple[Diagnosis, list[Step]]:
    """One call (plus one retry on a bad reply) returning a Diagnosis."""
    messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
    schema = diagnosis_schema()
    steps: list[Step] = []
    for _attempt in range(2):
        resp = llm.complete(system, list(messages), max_tokens=max_tokens, json_schema=schema)
        add_usage(usage, resp)
        problem = response_problem(resp)
        if problem is None:
            try:
                diagnosis = Diagnosis.model_validate_json(resp.text)
                steps.append(Step(index=len(steps), raw_llm_text=resp.text))
                return diagnosis, steps
            except ValidationError as e:
                problem = f"invalid Diagnosis: {str(e)[:600]}"
        steps.append(Step(index=len(steps), raw_llm_text=resp.text, error=problem))
        messages += [
            {"role": "assistant", "content": resp.text or "(empty reply)"},
            {"role": "user", "content": f"Your reply was rejected: {problem}. "
                                        "Reply with one valid Diagnosis JSON object."},
        ]
    return Diagnosis.abstention("model output invalid twice"), steps


class _SingleShotBase:
    name: str
    rag = False

    def __init__(self, budgets: Budgets | dict[str, Any] | None = None):
        self.budgets = budgets if isinstance(budgets, Budgets) else Budgets.from_config(budgets)
        self.system = single_shot_system(self.rag)

    def _context(self, workspace: Workspace, alert: Alert) -> tuple[str, list[ToolResult]]:
        return render_alert(alert), []

    def diagnose(self, workspace: Workspace, alert: Alert, llm: LLMClient | None) -> RunTrace:
        if llm is None:
            raise ValueError(f"{self.name} needs an LLM client")
        started_at, t0 = now(), time.perf_counter()
        usage = Usage()
        steps: list[Step] = []
        ledger: list[ToolResult] = []
        error = None
        try:
            user, ledger = self._context(workspace, alert)
            diagnosis, steps = single_shot(llm, self.system, user, usage, self.budgets.max_tokens)
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
            diagnosis = Diagnosis.abstention(f"run failed: {error}")
        usage.wall_s = round(time.perf_counter() - t0, 3)
        incident_id = incident_id_from_alert(alert)
        return RunTrace(
            run_uid=new_run_uid(self.name, incident_id, llm.model),
            incident_id=incident_id, config=self.name, model=llm.model,
            git_commit=git_commit(), started_at=started_at, alert=alert,
            steps=steps, ledger=ledger, diagnosis=diagnosis, usage=usage, error=error,
        )


class AlertOnlyDiagnoser(_SingleShotBase):
    """Config 1: the LLM sees only the alert."""

    name = "alert_only"


class RAGDiagnoser(_SingleShotBase):
    """Configs 2-4: retrieve top-k for a query built from the alert, then one call."""

    rag = True

    def __init__(
        self, mode: RAGMode, retriever_factory: RetrieverFactory, k: int = 8, *,
        graph_loader: Callable[[Workspace], Any] = default_graph_loader,
        budgets: Budgets | dict[str, Any] | None = None,
    ):
        super().__init__(budgets)
        self.name = mode
        self.retriever_factory = retriever_factory
        self.k = k
        self.graph_loader = graph_loader

    def _context(self, workspace: Workspace, alert: Alert) -> tuple[str, list[ToolResult]]:
        retriever = self.retriever_factory(workspace, self.graph_loader(workspace))
        query = build_query(alert)
        hits = retriever.search(
            query, self.k, failing_node=alert.failing_node,
            incident_date=alert.timestamp.date().isoformat(),
        )
        ledger: list[ToolResult] = []
        seen: set[str] = set()
        for h in hits:
            if h.chunk.chunk_id not in seen:
                seen.add(h.chunk.chunk_id)
                ledger.append(hit_to_ledger(h, query, self.k))
        return render_alert(alert) + "\n\n" + render_context(hits), ledger
