"""query_lineage: neighbours of a node in the lineage graph, edge types and blast radius."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from lineage_lens.schemas import ToolContext
from lineage_lens.tools.base import BaseTool, ToolError, ToolInput


class QueryLineage(BaseTool):
    name = "query_lineage"
    description = (
        "Walk the lineage graph from a node id (source.*, model.*, test.*, exposure.*, task.*). "
        "direction: 'up' (what feeds it), 'down' (what it feeds) or 'both'; depth = hops "
        "(default 2). Returns neighbour nodes with types, the edges between them, "
        "attached tests, and the node's downstream blast radius."
    )

    class Input(ToolInput):
        node: str = Field(min_length=1)
        direction: Literal["up", "down", "both"] = "both"
        depth: int = Field(default=2, ge=1, le=10)

    def _run(self, ctx: ToolContext, args: Input) -> tuple[Any, str, list[str]]:
        g = ctx.graph
        if args.node not in g:
            close = [n for n in g.nodes if args.node.split(".")[-1] in n][:5]
            hint = f"; did you mean: {', '.join(close)}" if close else ""
            raise ToolError(f"unknown lineage node {args.node!r}{hint}")

        up = g.upstream(args.node, args.depth) if args.direction in ("up", "both") else []
        down = g.downstream(args.node, args.depth) if args.direction in ("down", "both") else []
        keep = {args.node, *up, *down}
        edges = [{"src": u, "dst": v, "type": t} for u, v, t in g.edges() if u in keep and v in keep]
        info = g.node(args.node)
        blast = g.blast_radius(args.node)

        def desc(n: str) -> dict[str, str]:
            return {"node_id": n, "type": g.node(n).type}

        data = {
            "node": info.model_dump(), "direction": args.direction, "depth": args.depth,
            "upstream": [desc(n) for n in up], "downstream": [desc(n) for n in down],
            "edges": edges, "tests": list(info.tests), "blast_radius": blast,
        }

        lines = [f"{args.node} ({info.type})"]
        if args.direction in ("up", "both"):
            lines.append(f"Upstream (depth {args.depth}): " + (", ".join(up) or "none"))
        if args.direction in ("down", "both"):
            lines.append(f"Downstream (depth {args.depth}): " + (", ".join(down) or "none"))
        lines.append("Edges: " + "; ".join(f"{e['src']} -{e['type']}-> {e['dst']}" for e in edges))
        if info.tests:
            lines.append("Tests: " + ", ".join(info.tests))
        lines.append("Blast radius: " + (", ".join(blast) or "none"))
        return data, "\n".join(lines), [args.node, *up, *down]
