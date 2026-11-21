"""Heuristic baseline (no LLM): blame the nearest upstream component that shows a change or an anomaly.

Uses the same read-only tools as the agent, in a fixed order:
  1. orchestrator config changed since the last success         -> config_error
  2. SQL of a model upstream of (or at) a failing node changed   -> join_fanout
  3. schema of an upstream raw table changed                    -> schema_drift
  4. upstream raw tables, nearest first:
       repeated values in the first (key) column                -> duplicate_delivery
       latest date before the run date                          -> late_partition
       any column with nulls                                     -> null_rate_spike
Abstains when nothing is found. It answers the question "does an expensive agent earn its cost?"
"""

from __future__ import annotations

from agent.schemas import Candidate, Diagnosis
from tools.toolbox import ToolBox

DATE_TYPES = ("DATE", "TIMESTAMP")


def _nearest_upstream(box: ToolBox, failing: list[str]) -> list[tuple[str, int, str]]:
    """(unique_id, distance, resource_type) of upstream non-test nodes, failing models included at 0."""
    best: dict[str, tuple[int, str]] = {}
    g = box.env.graph
    for f in failing:
        if g.nodes[f]["resource_type"] == "model":
            best[f] = (0, "model")
        r = box.call("query_lineage", {"node": f, "direction": "upstream"})
        for n in (r["result"] or {}).get("nodes", []):
            if n["resource_type"] != "test" and (n["unique_id"] not in best or n["distance"] < best[n["unique_id"]][0]):
                best[n["unique_id"]] = (n["distance"], n["resource_type"])
    return sorted(((u, d, t) for u, (d, t) in best.items()), key=lambda x: (x[1], x[0]))


def diagnose(box: ToolBox) -> Diagnosis:
    run = box.call("get_failed_run", {})["result"]
    failing = [f["node"] for f in run["failures"]]
    upstream = _nearest_upstream(box, failing)
    names = {u: box.env.graph.nodes[u]["name"] for u, _, _ in upstream}
    found: list[Candidate] = []
    cited: list[str] = []

    def hit(component: str, fault: str, conf: float, evidence_id: str):
        if not any(c.component == component for c in found):
            found.append(Candidate(component=component, fault_type=fault, confidence=conf))
            cited.append(evidence_id)

    cfg = box.call("inspect_schema_config_diff", {"scope": "config"})
    if cfg["ok"] and cfg["result"]["changes"]:
        hit("orchestrator.run_config", "config_error", 0.8, cfg["evidence_id"])

    code = box.call("inspect_schema_config_diff", {"scope": "code"})
    changed = {c["object"] for c in (code["result"] or {}).get("changes", []) if c["change"] == "modified"}
    for u, _, t in upstream:
        if t == "model" and u in changed:
            hit(names[u], "join_fanout", 0.7, code["evidence_id"])

    schema = box.call("inspect_schema_config_diff", {"scope": "schema"})
    drifted = {c["object"].rsplit(".", 1)[0] for c in (schema["result"] or {}).get("changes", [])
               if c["change"] in ("removed", "added", "type_changed")}
    for u, _, t in upstream:
        if t == "source" and names[u] in drifted:
            hit(names[u], "schema_drift", 0.7, schema["evidence_id"])

    for u, _, t in upstream:
        if t != "source" or len(found) >= 3:
            continue
        table = names[u]
        cols = box.call("run_readonly_sql", {"template": "table_columns", "params": {"table": table}})
        if not cols["ok"]:
            continue
        columns = [(r[0], r[1]) for r in cols["result"]["rows"]]
        key = columns[0][0]
        dup = box.call("run_readonly_sql", {"template": "duplicate_keys", "params": {"table": table, "column": key}})
        if dup["ok"] and dup["result"]["rows"]:
            hit(table, "duplicate_delivery", 0.6, dup["evidence_id"])
            continue
        late = False
        for c, typ in columns:
            if typ.split("(")[0] in DATE_TYPES or c.endswith(("_date", "_ts", "_at")):
                mm = box.call("run_readonly_sql", {"template": "min_max", "params": {"table": table, "column": c}})
                if mm["ok"] and mm["result"]["rows"] and str(mm["result"]["rows"][0][1])[:10] < run["run_date"]:
                    hit(table, "late_partition", 0.5, mm["evidence_id"])
                    late = True
                    break
        if late:
            continue
        for c, _ in columns:
            nr = box.call("run_readonly_sql", {"template": "null_rate", "params": {"table": table, "column": c}})
            if nr["ok"] and nr["result"]["rows"] and (nr["result"]["rows"][0][1] or 0) > 0:
                hit(table, "null_rate_spike", 0.5, nr["evidence_id"])
                break

    if not found:
        return Diagnosis(abstain=True, root_cause=None, fault_type=None, confidence=0.0, candidates=[],
                         causal_path=[], cited_evidence=[], explanation="No change or anomaly found upstream.")
    top = found[0]
    path = box.call("query_lineage", {"node": top.component, "direction": "path", "target": failing[0]}) \
        if top.component != "orchestrator.run_config" else None
    causal = [n["name"] for n in (path["result"] or {}).get("nodes", [])] if path and path["ok"] else []
    return Diagnosis(abstain=False, root_cause=top.component, fault_type=top.fault_type, confidence=top.confidence,
                     candidates=found[:3], causal_path=causal, cited_evidence=cited[:3],
                     explanation=f"First change or anomaly found upstream of {', '.join(failing)}.")
