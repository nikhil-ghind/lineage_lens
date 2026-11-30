"""Lineage graph built from dbt's manifest.json plus lineage_extras.json (§5.3, A2).

Edges point in the direction data flows:
  upstream --depends_on--> downstream   (source/model -> model, model -> exposure)
  extract_task --produces--> source
  model/source --tested_by--> test
"""

from __future__ import annotations

import json
from collections import deque
from pathlib import Path
from typing import Any

import networkx as nx

from lineage_lens.schemas import EdgeType, NodeInfo

_MANIFEST_SECTIONS = {
    "nodes": None,          # models, tests, seeds, snapshots (type from resource_type)
    "sources": "source",
    "exposures": "exposure",
}
_KEEP_RESOURCE_TYPES = {"model", "test", "seed", "snapshot", "source", "exposure"}
_BLAST_TYPES = {"model", "snapshot", "exposure"}


class LineageGraph:
    def __init__(self, g: nx.DiGraph):
        self._g = g

    # ------------------------------------------------------------------ build
    @classmethod
    def from_manifest(cls, manifest: Path, extras: Path | None = None) -> "LineageGraph":
        data = json.loads(Path(manifest).read_text())
        g = nx.DiGraph()
        for section, forced_type in _MANIFEST_SECTIONS.items():
            for node_id, node in data.get(section, {}).items():
                rtype = forced_type or node.get("resource_type")
                if rtype not in _KEEP_RESOURCE_TYPES:
                    continue
                g.add_node(node_id, info=_node_info(node_id, rtype, node))
        for section in ("nodes", "exposures"):
            for node_id, node in data.get(section, {}).items():
                if node_id not in g:
                    continue
                is_test = g.nodes[node_id]["info"].type == "test"
                for dep in node.get("depends_on", {}).get("nodes", []):
                    if dep not in g:
                        continue
                    if is_test:
                        g.add_edge(dep, node_id, type="tested_by")
                    else:
                        g.add_edge(dep, node_id, type="depends_on")
        for test_id, info in [(n, d["info"]) for n, d in g.nodes(data=True)]:
            if info.type != "test":
                continue
            for parent in g.predecessors(test_id):
                g.nodes[parent]["info"].tests.append(test_id)
        if extras is not None and Path(extras).exists():
            cls._add_extras(g, json.loads(Path(extras).read_text()))
        return cls(g)

    @staticmethod
    def _add_extras(g: nx.DiGraph, extras: dict[str, Any]) -> None:
        for n in extras.get("nodes", []):
            g.add_node(n["id"], info=NodeInfo(node_id=n["id"], type=n["type"], name=n["name"]))
        for e in extras.get("edges", []):
            g.add_edge(e["src"], e["dst"], type=e["type"])

    # ------------------------------------------------------------------ queries
    def __contains__(self, node_id: str) -> bool:
        return node_id in self._g

    @property
    def nodes(self) -> list[str]:
        return sorted(self._g.nodes)

    def node(self, node_id: str) -> NodeInfo:
        if node_id not in self._g:
            raise KeyError(f"unknown lineage node: {node_id}")
        return self._g.nodes[node_id]["info"]

    def edge_type(self, src: str, dst: str) -> EdgeType | None:
        if not self._g.has_edge(src, dst):
            return None
        return self._g.edges[src, dst]["type"]

    def edges(self) -> list[tuple[str, str, str]]:
        return sorted((u, v, d["type"]) for u, v, d in self._g.edges(data=True))

    def upstream(self, node_id: str, depth: int = 99, include_tests: bool = False) -> list[str]:
        return self._bfs(node_id, depth, self._g.predecessors, include_tests)

    def downstream(self, node_id: str, depth: int = 99, include_tests: bool = False) -> list[str]:
        return self._bfs(node_id, depth, self._g.successors, include_tests)

    def distance(self, a: str, b: str) -> int | None:
        """Undirected shortest-path length, ignoring test nodes. None if not connected."""
        if a not in self._g or b not in self._g:
            return None
        und = self._g.subgraph(
            [n for n in self._g if self.node(n).type != "test" or n in (a, b)]
        ).to_undirected(as_view=True)
        try:
            return nx.shortest_path_length(und, a, b)
        except nx.NetworkXNoPath:
            return None

    def is_path(self, path: list[str]) -> bool:
        """True if path is non-empty and every consecutive pair is a directed edge."""
        if not path or any(n not in self._g for n in path):
            return False
        return all(self._g.has_edge(u, v) for u, v in zip(path, path[1:], strict=False))

    def blast_radius(self, node_id: str) -> list[str]:
        """Downstream models, snapshots and exposures (sorted)."""
        return sorted(n for n in self.downstream(node_id) if self.node(n).type in _BLAST_TYPES)

    def topological_order(self) -> list[str]:
        return list(nx.lexicographical_topological_sort(self._g))

    def subgraph(self, nodes: list[str], radius: int = 1) -> dict[str, Any]:
        """Nodes within `radius` hops (either direction) of `nodes`, for the UI and prompts."""
        keep: set[str] = set()
        for n in nodes:
            if n not in self._g:
                continue
            keep.add(n)
            keep.update(self.upstream(n, radius))
            keep.update(self.downstream(n, radius))
        return {
            "nodes": [self.node(n).model_dump() for n in sorted(keep)],
            "edges": [
                {"src": u, "dst": v, "type": t}
                for u, v, t in self.edges() if u in keep and v in keep
            ],
        }

    # ------------------------------------------------------------------ helpers
    def _bfs(self, start: str, depth: int, nbrs, include_tests: bool) -> list[str]:
        if start not in self._g:
            raise KeyError(f"unknown lineage node: {start}")
        seen = {start}
        out: list[str] = []
        q = deque([(start, 0)])
        while q:
            n, d = q.popleft()
            if d >= depth:
                continue
            for m in nbrs(n):
                if m in seen:
                    continue
                seen.add(m)
                if not include_tests and self.node(m).type == "test":
                    continue
                out.append(m)
                q.append((m, d + 1))
        return sorted(out)


def _node_info(node_id: str, rtype: str, node: dict[str, Any]) -> NodeInfo:
    return NodeInfo(
        node_id=node_id,
        type=rtype,  # type: ignore[arg-type]
        name=node.get("name", node_id.split(".")[-1]),
        columns=sorted((node.get("columns") or {}).keys()),
        materialized=(node.get("config") or {}).get("materialized"),
        path=node.get("original_file_path"),
    )
