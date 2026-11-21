"""The two lineage-aware reranking signals (contribution 1). Computed only from a case's visible data.

lineage_proximity: 1 / (1 + d), where d is the number of hops the document's component sits
    upstream of the nearest failing node (0 for a failing model itself). Tests are checks, not
    causes, so test components always score 0 (the same rule blast radius uses). Components that
    are downstream of or unrelated to every failing node, and documents with no component in this
    pipeline (runbooks, references, past incidents), score 0; the latter count as off-graph.
temporal_overlap: 1 if the document's component changed between the last successful run and
    the failed run (model SQL, raw source schema, or orchestrator configuration), else 0. The
    component's version therefore falls inside the failure window.
"""

from __future__ import annotations

from functools import cached_property

import networkx as nx

from tools.env import CaseEnv

ORCHESTRATOR = "orchestrator.run_config"


def doc_component(doc: dict) -> str | None:
    meta = doc.get("meta") or {}
    return meta.get("node") or meta.get("component")


class CaseSignals:
    def __init__(self, env: CaseEnv):
        self.env = env

    @cached_property
    def failing(self) -> list[str]:
        return [f["node"] for f in self.env.alert["failures"]]

    @cached_property
    def upstream_distance(self) -> dict[str, int]:
        """Min directed hops from each node to the nearest failing node (nodes that reach a failure)."""
        g = self.env.graph.reverse(copy=False)
        best: dict[str, int] = {}
        for f in self.failing:
            if f not in g:
                continue
            for n, d in nx.single_source_shortest_path_length(g, f).items():
                best[n] = min(d, best.get(n, d))
        return best

    @cached_property
    def changed(self) -> set[str]:
        env, g = self.env, self.env.graph
        out: set[str] = set()
        before = env.json("history/last_success/manifest.json")["nodes"]
        after = env.json("manifest.json")["nodes"]
        for uid, node in after.items():
            if uid in before and before[uid].get("raw_code") != node.get("raw_code"):
                out.add(uid)
        snap = env.json("history/last_success/schema_snapshot.json")
        con = env.connect()
        try:
            now: dict[str, dict] = {}
            for t, c, typ in con.execute(
                "select table_name, column_name, data_type from information_schema.columns where table_schema = 'raw'"
            ).fetchall():
                now.setdefault(t, {})[c] = typ
        finally:
            con.close()
        sources = {d["name"]: uid for uid, d in g.nodes(data=True) if d["resource_type"] == "source"}
        for table in set(snap) | set(now):
            if snap.get(table, {}).get("columns") != now.get(table) and f"raw.{table}" in sources:
                out.add(sources[f"raw.{table}"])
        if env.json("history/last_success/run_config.json") != env.json("run_config.json"):
            out.add(ORCHESTRATOR)
        return out

    def on_graph(self, doc: dict) -> bool:
        c = doc_component(doc)
        return c is not None and c in self.env.graph

    def lineage_proximity(self, doc: dict) -> float:
        c = doc_component(doc)
        if c is None or c not in self.upstream_distance or self.env.graph.nodes[c]["resource_type"] == "test":
            return 0.0
        return 1.0 / (1 + self.upstream_distance[c])

    def temporal_overlap(self, doc: dict) -> float:
        return 1.0 if doc_component(doc) in self.changed else 0.0
