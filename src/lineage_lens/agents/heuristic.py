"""Rule-based lineage heuristic baseline (A16). No LLM.

1. Collect anomalies with the real tools (so every claim has an evidence id):
   failing tests / errored nodes / failed monitors (`get_failed_run`), day1->day2
   column, SQL, var, extract-config and change-log changes (`inspect_schema_config_diff`),
   extract-log WARN/ERROR lines (`search_task_logs`), and, for a failing not_null /
   unique test, a null-rate / duplicate-key check on every upstream table that has the
   tested column (`run_readonly_sql`).
2. Keep anomalies on nodes that reach the alert's failing node; pick the furthest
   upstream one (ties: the stronger anomaly kind in `KIND_PRIORITY`).
3. Map its kind to a fault type (`KIND_TO_FAULT`) and move the root to the node the
   gold convention uses for that fault (extract task / source / model).
4. Causal path = shortest lineage path to the alert; blast radius from the graph.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Any

from lineage_lens.agents.common import (
    default_graph_loader,
    git_commit,
    incident_id_from_alert,
    new_run_uid,
    now,
)
from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import (
    Alert,
    Diagnosis,
    EvidenceItem,
    FaultType,
    LLMClient,
    RuledOut,
    RunTrace,
    Step,
    ToolContext,
    ToolResult,
    Usage,
    Workspace,
)
from lineage_lens.tools import TOOLS, EvidenceLedger, make_context, node_to_table, table_to_node
from lineage_lens.tools.diff import _model_sql, _uses_var

# Anomaly kind -> fault type.
KIND_TO_FAULT: dict[str, FaultType] = {
    "column_dropped": "schema_drift",
    "column_renamed": "schema_drift",
    "column_missing_error": "schema_drift",
    "column_retyped": "numeric_type_change",
    "extract_403": "permission_failure",
    "extract_timeout": "api_timeout",
    "extract_parse_error": "broken_source_import",
    "extract_other": "broken_source_import",
    "extract_config": "late_partition",
    "freshness": "late_partition",
    "not_null_fail": "null_spike",
    "nulls_found": "null_spike",
    "unique_fail_staging": "duplicate_delivery",
    "dup_keys_staging": "duplicate_delivery",
    "unique_fail_mart": "join_fanout",
    "dup_keys_mart": "join_fanout",
    "model_sql": "incorrect_join_type",
    "model_sql_error": "upstream_dependency_failure",
    "dbt_var": "config_error",
    "dbt_var_watermark": "stale_incremental",
    "node_error": "upstream_dependency_failure",
    "row_count": "incorrect_join_type",
    "test_fail": "null_spike",
}
# Higher wins when two anomalies are equally far upstream.
KIND_PRIORITY = {k: i for i, k in enumerate([
    "test_fail", "row_count", "node_error", "freshness", "not_null_fail",
    "unique_fail_staging", "unique_fail_mart", "nulls_found", "dup_keys_staging",
    "dup_keys_mart", "column_missing_error", "extract_config", "dbt_var", "dbt_var_watermark",
    "model_sql", "model_sql_error", "column_retyped", "column_dropped", "column_renamed",
    "extract_other", "extract_parse_error", "extract_timeout", "extract_403",
])}
# Where the gold convention puts the root (docs/workspace_format.md §8).
EXTRACT_TASK_FAULTS = {"late_partition", "duplicate_delivery", "broken_source_import",
                       "permission_failure", "api_timeout"}
SOURCE_FAULTS = {"schema_drift", "numeric_type_change", "null_spike", "join_fanout"}


@dataclass
class Anomaly:
    node: str
    kind: str
    evidence_id: str
    detail: str


def classify_message(msg: str) -> str | None:
    m = msg.lower()
    if "403" in m or "forbidden" in m or "permission" in m:
        return "extract_403"
    if "timeout" in m or "timed out" in m:
        return "extract_timeout"
    if "parse" in m or "malformed" in m:
        return "extract_parse_error"
    return None


def shortest_path(graph: LineageGraph, src: str, dst: str) -> list[str] | None:
    """Directed shortest path src -> dst (non-test nodes), lexicographically smallest."""
    if src == dst:
        return [src]
    prev: dict[str, str] = {}
    q, seen = deque([src]), {src}
    while q:
        n = q.popleft()
        for m in graph.downstream(n, depth=1):
            if m in seen:
                continue
            seen.add(m)
            prev[m] = n
            if m == dst:
                path = [m]
                while path[-1] != src:
                    path.append(prev[path[-1]])
                return path[::-1]
            q.append(m)
    return None


def tested_column(test_name: str, columns: set[str]) -> str | None:
    """'not_null_fct_orders_customer_id' + columns of the attached table -> 'customer_id'."""
    hits = [c for c in columns if test_name.endswith("_" + c)]
    return max(hits, key=len) if hits else None


class HeuristicDiagnoser:
    name = "heuristic"

    def __init__(self, graph_loader=default_graph_loader):
        self.graph_loader = graph_loader

    # ------------------------------------------------------------------ tool calls
    def _call(self, tool: str, args: dict[str, Any]) -> ToolResult:
        result = TOOLS[tool].run(self._ctx, args)
        self._usage.n_tool_calls += 1
        if not self._ledger.add(result):
            self._usage.n_repeat_calls += 1
        self._steps.append(Step(index=len(self._steps), tool_result=result,
                                error=None if result.ok else str(result.data.get("error"))))
        return result

    # ------------------------------------------------------------------ anomalies
    def _run_anomalies(self, alert: Alert, g: LineageGraph) -> list[Anomaly]:
        out: list[Anomaly] = []
        r = self._call("get_failed_run", {"run_id": alert.run_id})
        if not r.ok:
            return out
        ev = r.evidence_id
        for n in r.data["failing_nodes"]:
            node, msg = n["node_id"], n.get("message", "")
            if n.get("attached_node"):     # a test
                target = n["attached_node"]
                name = node.split(".")[2] if node.count(".") >= 2 else node
                is_staging = g.node(target).type == "source" or \
                    g.node(target).name.startswith("stg_")
                if "not_null" in name:
                    kind = "not_null_fail"
                elif "unique" in name:
                    kind = "unique_fail_staging" if is_staging else "unique_fail_mart"
                else:
                    kind = "test_fail"
                out.append(Anomaly(target, kind, ev, f"{node}: {msg}"))
                self._failed_tests.append((name, target, kind))
            elif n["status"] == "error":
                low = msg.lower()
                if "column" in low and ("not found" in low or "does not" in low
                                        or "binder" in low):
                    kind = "column_missing_error"
                else:
                    kind = classify_message(msg) or "node_error"
                    if kind != "node_error" and g.node(node).type != "extract_task":
                        kind = "node_error"
                out.append(Anomaly(node, kind, ev, msg))
                self._errored.add(node)
        for m in r.data["failed_monitors"]:
            kind = "freshness" if m["monitor"] == "freshness" else "row_count"
            out.append(Anomaly(m["node_id"], kind, ev, m["message"]))
        return out

    def _diff_anomalies(self, g: LineageGraph) -> list[Anomaly]:
        r = self._call("inspect_schema_config_diff", {})
        if not r.ok:
            return []
        d, ev, out = r.data, r.evidence_id, []
        for table, c in d["column_changes"]["tables"].items():
            node = table_to_node(g, table)
            if node is None:
                continue
            for kind, key in (("column_dropped", "dropped"), ("column_renamed", "renamed_like"),
                              ("column_retyped", "type_changed")):
                if c[key]:
                    out.append(Anomaly(node, kind, ev, f"{table}: {key} {c[key]}"))
        path_to_node = {g.node(n).path: n for n in g.nodes if g.node(n).path}
        for path in d["sql_diffs"]:
            node = path_to_node.get(path)
            if node:
                kind = "model_sql_error" if node in self._errored else "model_sql"
                out.append(Anomaly(node, kind, ev, f"SQL changed: {path}"))
        sql2 = _model_sql(self._ctx, 2)
        for var in d["var_changes"]:
            kind = "dbt_var_watermark" if "watermark" in var.lower() else "dbt_var"
            for path, sql in sql2.items():
                node = path_to_node.get(path)
                if node and _uses_var(sql, var):
                    out.append(Anomaly(node, kind, ev, f"dbt var {var} changed"))
        for t in d["extract_config_changes"]:
            for node in g.nodes:
                if node.startswith("task.") and node.endswith(f".extract_{t}"):
                    out.append(Anomaly(node, "extract_config", ev, f"extract config {t}"))
        for e in d["change_log"]:
            kind = {"model_sql": "model_sql", "dbt_var": "dbt_var"}.get(e["kind"])
            if kind is None:
                continue
            for f in e["files"]:
                node = path_to_node.get(f)
                if node:
                    if kind == "model_sql" and node in self._errored:
                        kind = "model_sql_error"
                    out.append(Anomaly(node, kind, ev, f"change {e['change_id']}"))
        return out

    def _log_anomalies(self, g: LineageGraph) -> list[Anomaly]:
        out: list[Anomaly] = []
        for level in ("WARN", "ERROR"):
            r = self._call("search_task_logs", {"query": level, "day": 2, "max_hits": 50})
            if not r.ok:
                continue
            for h in r.data["hits"]:
                node = h.get("node")
                if h.get("level") != level or not node or not node.startswith("task.") \
                        or node not in g:
                    continue
                kind = classify_message(h["line"]) or "extract_other"
                out.append(Anomaly(node, kind, r.evidence_id, h["line"]))
        return out

    def _data_anomalies(self, g: LineageGraph) -> tuple[list[Anomaly], list[tuple[str, str]]]:
        """Null-rate / duplicate-key checks upstream of failing not_null / unique tests.

        Returns anomalies plus (node, evidence_id) of clean checks (alternatives ruled out).
        """
        out: list[Anomaly] = []
        clean: list[tuple[str, str]] = []
        allowed = self._ctx.allowed_tables
        for name, target, kind in self._failed_tests:
            table = node_to_table(g, target)
            col = tested_column(name, allowed.get(table or "", set()))
            if col is None or kind == "test_fail":
                continue
            nodes = [target] + g.upstream(target)
            for node in nodes:
                t = node_to_table(g, node)
                if g.node(node).type == "extract_task" or t not in allowed \
                        or col not in allowed[t]:
                    continue
                if kind == "not_null_fail":
                    r = self._call("run_readonly_sql",
                                   {"template": "null_rate", "table": t, "column": col})
                    bad = r.ok and any((row.get("null_count") or 0) > 0 for row in r.data["rows"])
                    akind = "nulls_found"
                else:
                    r = self._call("run_readonly_sql",
                                   {"template": "duplicate_keys", "table": t, "column": col})
                    bad = r.ok and bool(r.data["rows"])
                    akind = "dup_keys_staging" if kind == "unique_fail_staging" else "dup_keys_mart"
                if bad:
                    out.append(Anomaly(node, akind, r.evidence_id, f"{t}.{col}"))
                elif r.ok:
                    clean.append((node, r.evidence_id))
        return out, clean

    # ------------------------------------------------------------------ main
    def diagnose(self, workspace: Workspace, alert: Alert, llm: LLMClient | None = None
                 ) -> RunTrace:
        started_at, t0 = now(), time.perf_counter()
        self._usage, self._steps, self._ledger = Usage(), [], EvidenceLedger()
        self._failed_tests: list[tuple[str, str, str]] = []
        self._errored: set[str] = set()
        error = None
        ctx: ToolContext | None = None
        try:
            g = self.graph_loader(workspace)
            ctx = self._ctx = make_context(workspace, g, None)
            diagnosis = self._diagnose(alert, g)
        except Exception as e:  # noqa: BLE001
            error = f"{type(e).__name__}: {e}"
            diagnosis = Diagnosis.abstention(f"heuristic failed: {error}")
        finally:
            if ctx is not None:
                ctx.con.close()
        self._usage.wall_s = round(time.perf_counter() - t0, 3)
        incident_id = incident_id_from_alert(alert)
        model = llm.model if llm is not None else "rule-based"
        return RunTrace(
            run_uid=new_run_uid(self.name, incident_id, model), incident_id=incident_id,
            config="heuristic", model=model, git_commit=git_commit(), started_at=started_at,
            alert=alert, steps=self._steps, ledger=self._ledger.items(), diagnosis=diagnosis,
            usage=self._usage, error=error,
        )

    def _diagnose(self, alert: Alert, g: LineageGraph) -> Diagnosis:
        fail = alert.failing_node
        anomalies = self._run_anomalies(alert, g)
        anomalies += self._diff_anomalies(g)
        anomalies += self._log_anomalies(g)
        data, clean = self._data_anomalies(g)
        anomalies += data
        lineage = self._call("query_lineage", {"node": fail, "direction": "up", "depth": 10})

        # anomalies on a path to the alert, furthest upstream first
        scored = []
        for a in anomalies:
            if a.node not in g:
                continue
            path = shortest_path(g, a.node, fail)
            if path is not None:
                scored.append((len(path), KIND_PRIORITY.get(a.kind, -1), a, path))
        if not scored:
            return Diagnosis.abstention("no anomaly found on any path to the alert")
        scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
        _, _, best, _ = scored[0]
        fault = KIND_TO_FAULT.get(best.kind, "upstream_dependency_failure")
        root = self._conventional_root(best.node, fault, g)
        path = shortest_path(g, root, fail) or [root]

        evidence = [EvidenceItem(claim=f"{best.kind} on {best.node}: {best.detail}"[:300],
                                 evidence_id=best.evidence_id, tool=self._tool_of(best))]
        symptom = next((a for a in anomalies if a.node == fail), None)
        if symptom is not None and symptom.evidence_id != best.evidence_id:
            evidence.append(EvidenceItem(claim=f"symptom on {fail}: {symptom.detail}"[:300],
                                         evidence_id=symptom.evidence_id,
                                         tool=self._tool_of(symptom)))
        if lineage.ok:
            evidence.append(EvidenceItem(claim=f"lineage path {' -> '.join(path)}",
                                         evidence_id=lineage.evidence_id, tool=lineage.tool))
        anomalous = {a.node for a in anomalies}
        ruled: list[RuledOut] = []
        for node, ev in clean:
            if node != root and node not in path:
                ruled.append(RuledOut(component=node, reason="check found no anomaly",
                                      evidence_id=ev))
        if not ruled and lineage.ok:
            others = [n for n in lineage.target_nodes
                      if n not in path and n not in anomalous and g.node(n).type != "test"]
            if others:
                ruled.append(RuledOut(component=others[0],
                                      reason="no anomaly in run, diff or logs",
                                      evidence_id=lineage.evidence_id))
        return Diagnosis(
            root_cause_component=root, fault_type=fault, causal_path=path,
            blast_radius=g.blast_radius(root), evidence=evidence,
            alternatives_ruled_out=ruled[:3],
            recommended_next_action=f"Investigate {root} ({fault}); rule-based guess.",
            confidence=0.5, abstain=False,
        )

    def _tool_of(self, a: Anomaly) -> str:
        r = self._ledger.get(a.evidence_id)
        return r.tool if r else "unknown"

    @staticmethod
    def _conventional_root(node: str, fault: str, g: LineageGraph) -> str:
        t = g.node(node).type
        if fault in EXTRACT_TASK_FAULTS and t == "source":
            tasks = [n for n in g.upstream(node, 1) if g.node(n).type == "extract_task"]
            return tasks[0] if tasks else node
        if fault in SOURCE_FAULTS and t == "extract_task":
            sources = [n for n in g.downstream(node, 1) if g.node(n).type == "source"]
            return sources[0] if sources else node
        return node
