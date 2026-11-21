"""Which pipeline components a ledger entry or a diagnosis refers to.

Shared by the closure checker and the agent loop. Uses only the case's visible lineage graph.
"""

from __future__ import annotations

from lineage.graph import resolve

ORCHESTRATOR = "orchestrator.run_config"
_CONFIG_WORDS = ("orchestrator", "run_config", "run config", "ingest_tables", "run_date_offset")


def normalize(name: str | None, g) -> str | None:
    """Map a component name (short name, unique_id, schema-qualified, or a config word) to a unique_id,
    or to ORCHESTRATOR. None when it cannot be resolved."""
    if not name:
        return None
    s = str(name).strip().strip("`'\" ")
    if any(w in s.lower() for w in _CONFIG_WORDS):
        return ORCHESTRATOR
    tries = [s]
    if s.startswith(("main.", "dev.")):
        tries.append(s.split(".", 1)[1])
    if "." not in s:
        tries.append(f"raw.{s}")
    if s.count(".") >= 2 and s.startswith("raw."):  # raw.table.column
        tries.append(".".join(s.split(".")[:2]))
    for t in tries:
        try:
            return resolve(g, t)
        except KeyError:
            continue
    return None


def entry_components(entry: dict, g) -> set[str]:
    """Components an ok ledger entry examined: from its arguments and, for diffs and lineage, its result."""
    if not entry.get("ok"):
        return set()
    args, res, out = entry.get("args") or {}, entry.get("result") or {}, set()
    for key in ("node", "target"):
        if args.get(key):
            out.add(normalize(args[key], g))
    for v in (args.get("params") or {}).values():
        out.add(normalize(v, g))
    tool = entry["tool"]
    if tool == "inspect_schema_config_diff":
        if args.get("scope") == "config":
            out.add(ORCHESTRATOR)
        for c in res.get("changes", []):
            out.add(ORCHESTRATOR if args.get("scope") == "config" else normalize(c["object"], g))
    if tool == "query_lineage":
        out.update(res.get("path") or [])
    return {c for c in out if c}
