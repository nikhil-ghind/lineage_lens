"""Lineage graph built from a dbt manifest.json.

Nodes are dbt unique_ids (sources, models, tests, exposures). An edge u -> v
means v depends on u, so edges point downstream in the direction data flows.
"""

from __future__ import annotations

import json
from pathlib import Path

import networkx as nx

# Node types that count as "assets" for blast radius. Tests are checks, not assets.
ASSET_TYPES = {"source", "model", "seed", "snapshot", "exposure"}


def _short_name(uid: str, node: dict) -> str:
    if node["resource_type"] == "source":
        return f"{node['source_name']}.{node['name']}"
    return node["name"]


def load_graph(manifest_path: Path) -> nx.DiGraph:
    manifest = json.loads(Path(manifest_path).read_text())
    g = nx.DiGraph()
    entries = {**manifest["nodes"], **manifest["sources"], **manifest.get("exposures", {})}
    for uid, node in entries.items():
        g.add_node(
            uid,
            resource_type=node["resource_type"],
            name=_short_name(uid, node),
            schema=node.get("schema"),
            materialized=node.get("config", {}).get("materialized"),
        )
    for uid, node in entries.items():
        for parent in node.get("depends_on", {}).get("nodes", []):
            if parent in g:
                g.add_edge(parent, uid)
    return g


def resolve(g: nx.DiGraph, name: str) -> str:
    """Map a unique_id or a short name (e.g. 'stg_orders', 'raw.orders') to a unique_id."""
    if name in g:
        return name
    matches = [uid for uid, data in g.nodes(data=True) if data["name"] == name]
    if len(matches) != 1:
        raise KeyError(f"{name!r} matched {len(matches)} nodes")
    return matches[0]


def _within_depth(g: nx.DiGraph, start: str, depth: int | None, reverse: bool) -> set[str]:
    graph = g.reverse(copy=False) if reverse else g
    lengths = nx.single_source_shortest_path_length(graph, start, cutoff=depth)
    lengths.pop(start)
    return set(lengths)


def upstream(g: nx.DiGraph, node: str, depth: int | None = None, include_tests: bool = False) -> set[str]:
    nodes = _within_depth(g, resolve(g, node), depth, reverse=True)
    return nodes if include_tests else {n for n in nodes if g.nodes[n]["resource_type"] != "test"}


def downstream(g: nx.DiGraph, node: str, depth: int | None = None, include_tests: bool = False) -> set[str]:
    nodes = _within_depth(g, resolve(g, node), depth, reverse=False)
    return nodes if include_tests else {n for n in nodes if g.nodes[n]["resource_type"] != "test"}


def blast_radius(g: nx.DiGraph, node: str) -> set[str]:
    """Every downstream asset (models, exposures, ...) affected if `node` breaks. Tests excluded."""
    return {n for n in downstream(g, node) if g.nodes[n]["resource_type"] in ASSET_TYPES}


def causal_path(g: nx.DiGraph, cause: str, symptom: str) -> list[str] | None:
    """Shortest directed path from cause to symptom following data flow, or None."""
    try:
        return nx.shortest_path(g, resolve(g, cause), resolve(g, symptom))
    except nx.NetworkXNoPath:
        return None


def distance(g: nx.DiGraph, a: str, b: str) -> int | None:
    """Undirected hop distance between two nodes (lineage proximity). None if disconnected.

    Paths may not pass through test nodes: a relationships test touching two
    models would otherwise create a shortcut that is not real data flow.
    """
    a, b = resolve(g, a), resolve(g, b)
    keep = {n for n, d in g.nodes(data=True) if d["resource_type"] != "test"} | {a, b}
    try:
        return nx.shortest_path_length(g.subgraph(keep).to_undirected(as_view=True), a, b)
    except nx.NetworkXNoPath:
        return None
