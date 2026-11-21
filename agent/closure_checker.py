"""Deterministic evidence-closure checker (config 5b).

Checks the five closure conditions against the evidence ledger, never against the model's
own narrative. Each condition returns (met, reason) so failures can be fed back to the planner.

  C1 symptom confirmed     an ok get_failed_run observation lists at least one failing node
  C2 candidate identified  the diagnosis names a root cause that resolves to a component of this
                           pipeline (or the orchestrator config)
  C3 causal link traced    on-graph root: an ok query_lineage observation connects the root to a
                           failing node (a path, the root in a failing node's upstream set, or a
                           failing node in the root's downstream set / blast radius).
                           orchestrator root: an ok config diff shows a change AND an ok log search
                           has hits (config cannot be traced through lineage)
  C4 alternative tested    an ok SQL or diff observation examined some component other than the root
                           (lineage walks and document retrieval do not count as testing)
  C5 claims cited          the diagnosis cites at least one ledger entry; every cited ev- id exists and
                           succeeded; every cited doc id was actually returned by a retrieval call;
                           at least one cited entry examined the root component
"""

from __future__ import annotations

from dataclasses import dataclass

from agent.components import ORCHESTRATOR, entry_components, normalize

CONDITIONS = {
    1: "symptom independently confirmed by a tool observation",
    2: "a candidate root cause component is identified",
    3: "a causal link from that component to the symptom is traced through lineage",
    4: "at least one alternative explanation was tested",
    5: "every material claim is tied to a reproducible evidence id",
}


@dataclass
class ConditionResult:
    id: int
    met: bool
    reason: str


def _ok(entries, tool=None):
    return [e for e in entries if e.get("ok") and (tool is None or e["tool"] == tool)]


def check(diagnosis: dict, entries: list[dict], g) -> list[ConditionResult]:
    out: list[ConditionResult] = []
    runs = [e for e in _ok(entries, "get_failed_run") if e["result"]["failures"]]
    failing = {f["node"] for e in runs for f in e["result"]["failures"]}
    out.append(ConditionResult(1, bool(runs), f"{len(runs)} get_failed_run observation(s) with failures"
                               if runs else "no get_failed_run observation lists a failure"))

    root = None if diagnosis.get("abstain") else normalize(diagnosis.get("root_cause"), g)
    out.append(ConditionResult(2, root is not None, f"root cause resolves to {root}" if root
                               else f"root cause {diagnosis.get('root_cause')!r} does not resolve to a component"))

    linked, why = False, "no root cause to trace"
    if root == ORCHESTRATOR:
        cfg = [e for e in _ok(entries, "inspect_schema_config_diff")
               if (e["args"] or {}).get("scope") == "config" and e["result"]["changes"]]
        logs = [e for e in _ok(entries, "search_task_logs") if e["result"]["hits"]]
        linked = bool(cfg and logs)
        why = f"config diff with changes: {bool(cfg)}; log search with hits: {bool(logs)}"
    elif root is not None:
        why = "no lineage observation connects the root cause to a failing node"
        for e in _ok(entries, "query_lineage"):
            r, start = e["result"], e["result"]["node"]
            nodes = {n["unique_id"] for n in r["nodes"]}
            if (r["direction"] == "path" and r.get("path") and r["path"][0] == root and r["path"][-1] in failing) \
                    or (r["direction"] == "upstream" and start in failing and root in nodes) \
                    or (r["direction"] in ("downstream", "blast_radius") and start == root and nodes & failing) \
                    or (start == root and root in failing):
                linked, why = True, f"{e['evidence_id']} ({r['direction']} from {start})"
                break
    out.append(ConditionResult(3, linked, why))

    probes = _ok(entries, "run_readonly_sql") + _ok(entries, "inspect_schema_config_diff")
    alt = [e for e in probes if entry_components(e, g) - {root}]
    out.append(ConditionResult(4, bool(alt) and root is not None,
                               f"{len(alt)} SQL or diff observation(s) examined another component" if alt
                               else "no SQL or diff observation examined any component other than the root"))

    cited = list(diagnosis.get("cited_evidence") or [])
    by_id = {e["evidence_id"]: e for e in entries}
    retrieved = {d["doc_id"] for e in _ok(entries, "retrieve_runbook_or_incident") for d in e["result"]["docs"]}
    ledger_cites = [c for c in cited if c in by_id]
    bad = [c for c in cited if (c in by_id and not by_id[c].get("ok")) or (c not in by_id and c not in retrieved)]
    about_root = [c for c in ledger_cites if root and root in entry_components(by_id[c], g)]
    met5 = bool(ledger_cites) and not bad and bool(about_root)
    reason = (f"cites {len(ledger_cites)} ledger entries, {len(about_root)} about the root" if met5 else
              "; ".join(x for x in [
                  "cites no ledger entry" if not ledger_cites else "",
                  f"invalid or unretrieved ids {bad}" if bad else "",
                  "no cited entry examined the root cause" if ledger_cites and not about_root else ""] if x))
    out.append(ConditionResult(5, met5, reason))
    return out


def closed(results: list[ConditionResult]) -> bool:
    return all(r.met for r in results)
