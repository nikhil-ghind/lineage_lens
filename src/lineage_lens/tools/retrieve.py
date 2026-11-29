"""retrieve_runbook_or_incident: delegates to ctx.retriever.search (§5.5)."""

from __future__ import annotations

import json
from typing import Any

from pydantic import Field

from lineage_lens.schemas import ToolContext
from lineage_lens.tools.base import BaseTool, ToolError, ToolInput
from lineage_lens.tools.guard import safe_path, sanitize

_SNIPPET = 300


def _alert_hints(ctx: ToolContext) -> tuple[str | None, str | None]:
    """failing_node and incident date from alert.json, passed to the retriever as hints."""
    p = safe_path(ctx.observable_dir, "alert.json")
    if not p.is_file():
        return None, None
    alert = json.loads(p.read_text())
    ts = alert.get("timestamp")
    return alert.get("failing_node"), (ts[:10] if isinstance(ts, str) else None)


class RetrieveRunbookOrIncident(BaseTool):
    name = "retrieve_runbook_or_incident"
    description = (
        "Search the knowledge base (runbooks per fault class and past-incident case cards) "
        "with a free-text query, e.g. 'not_null test failing nulls in foreign key'. "
        "Returns the top k chunks with their source and lineage tags."
    )

    class Input(ToolInput):
        query: str = Field(min_length=1)
        k: int = Field(default=5, ge=1, le=10)

    def _run(self, ctx: ToolContext, args: Input) -> tuple[Any, str, list[str]]:
        if ctx.retriever is None:
            raise ToolError("no retriever is configured for this run")
        failing_node, date = _alert_hints(ctx)
        hits = ctx.retriever.search(args.query, args.k, failing_node=failing_node,
                                    incident_date=date)
        data = {"query": args.query, "hits": [
            {"chunk_id": h.chunk.chunk_id, "source": h.chunk.source, "nodes": h.chunk.nodes,
             "text": h.chunk.text, "scores": h.scores, "on_graph": h.on_graph}
            for h in hits]}
        lines = [f"{len(hits)} knowledge hit(s) for {args.query!r}:"]
        for i, h in enumerate(hits, 1):
            text = h.chunk.text if len(h.chunk.text) <= _SNIPPET else h.chunk.text[:_SNIPPET] + "..."
            tags = f" nodes={','.join(h.chunk.nodes)}" if h.chunk.nodes else ""
            score = h.scores.get("final")
            score_s = f" score={score:.3f}" if isinstance(score, int | float) else ""
            lines.append(f"[{i}] {h.chunk.chunk_id} ({h.chunk.source}){tags}{score_s}\n"
                         + sanitize(text))
        targets = [n for h in hits for n in h.chunk.nodes]
        return data, "\n".join(lines), targets
