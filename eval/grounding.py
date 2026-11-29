"""Process and evidence grounding metrics, computed after the runs from the saved ledgers (D39).

These metrics were defined after the final runs were made. They read only run outputs (ledgers and
outcomes) plus the hidden labels, never call a model, and never change a run. They apply to every
configuration that leaves a ledger: the heuristic baseline (0) and the agents (5a, 5b, 5c).
Configurations 1 to 4 make no tool calls, so they have no ledger to score.

Process (gap 1)
  valid_call_rate   calls with a known tool and schema-valid arguments / all calls
  ok_call_rate      calls that ran without error / all calls
  exact_repeat_rate calls whose tool and arguments repeat an earlier call in the same case / all calls
  near_repeat_rate  calls that repeat an earlier call's probe: same tool, same scope, template or
                    direction, and the same examined components (exact repeats included) / all calls
  useful_call_rate  calls cited by the case's final diagnosis (released, or withheld when the release
                    was an abstention) / all calls
  Rates are pooled over all calls of a run. The seed retrieval of configs 5a to 5c is counted.

Evidence grounding (gap 2), against the curated evidence in each hidden label
  evidence_recall      share of the label's root-cause evidence items (E1, E2, ...) that some ok ledger
                       entry observed. Mean over cases.
  cited_precision      share of the ledger entries cited by a released diagnosis that match curated
                       evidence: a root-cause evidence item, a distractor evidence item (D1, D2), the gold
                       causal path (a lineage observation containing the gold root and a symptom node), or a retrieval that returned a relevant document. Pooled over cited
                       entries of answered cases.
  verified_rate        share of those cited ledger entries that, re-run now against the case's read-only
                       warehouse, reproduce their recorded result hash. Pooled.

Matching rules, by evidence kind (an entry must have succeeded):
  test_failure, model_error  get_failed_run lists the item's node as failing, or a log search returned
                             a FAIL or ERROR line naming that node
  sql_check                  run_readonly_sql examined a table the item's query reads
  code_diff                  code diff targeting the item's model, or untargeted (it compares every model)
  schema_diff                schema diff targeting the item's raw table, or untargeted
  config_diff                config diff targeting the item's key, or untargeted
  log_match                  a log search returned a line matching the item's pattern, or, for an
                             "absent" item, searched the right log for the table the pattern names
The rules are deliberately at the level of what was examined, not of the exact predicate checked,
because the agent can only run fixed templates. They are lenient in that sense, and the report says so.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from agent.components import entry_components, normalize
from benchmark.casework import CASES_DIR
from tools.env import CaseEnv
from tools.ledger import Ledger, canonical

LEDGER_CONFIGS = ("0_baseline", "5a_agent", "5b_checker", "5c_critic")
_TABLE_REF = re.compile(r"\b(?:from|join)\s+([A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)?)", re.I)
_PATTERN_TABLE = re.compile(r"raw\\?\.([a-z_]+)")


@lru_cache(maxsize=None)
def case_env(cid: str) -> CaseEnv:
    return CaseEnv(CASES_DIR / cid / "visible")


@lru_cache(maxsize=None)
def label_json(cid: str) -> dict:
    return json.loads((CASES_DIR / cid / "hidden" / "label.json").read_text())


# ----------------------------------------------------------------------------- matching

def _norm(name, g):
    return normalize(name, g) if name else None


def matches(item: dict, entry: dict, g) -> bool:
    """Does an ok ledger entry observe this curated evidence item?"""
    if not entry.get("ok"):
        return False
    kind, tool = item["kind"], entry["tool"]
    args, res = entry.get("args") or {}, entry.get("result") or {}
    if kind in ("test_failure", "model_error"):
        if tool == "search_task_logs":
            name = item["node"].split(".")[2]
            return any(name in h.get("text", "") and re.search(r"\b(FAIL|ERROR)\b", h.get("text", ""))
                       for h in res.get("hits", []))
        return tool == "get_failed_run" and item["node"] in {f["node"] for f in res.get("failures", [])}
    if kind == "sql_check":
        if tool != "run_readonly_sql":
            return False
        tables = {_norm(t, g) for t in _TABLE_REF.findall(item["query"] or "")} - {None}
        return bool(tables & entry_components(entry, g))
    if tool != "inspect_schema_config_diff":
        if kind == "log_match" and tool == "search_task_logs":
            return _log_match(item, args, res)
        return False
    scope, target = args.get("scope"), args.get("target")
    if kind == "code_diff":
        return scope == "code" and (not target or _norm(target, g) == _norm(item["node"], g))
    if kind == "schema_diff":
        return scope == "schema" and (not target or _norm(target, g) == _norm(f"raw.{item['table']}", g))
    if kind == "config_diff":
        return scope == "config" and (not target or item["key"] in str(target))
    return False


def _log_match(item: dict, args: dict, res: dict) -> bool:
    if args.get("log", "any") not in ("any", item.get("log")):
        return False
    pat = re.compile(item["pattern"], re.I)
    if any(pat.search(h.get("text", "")) for h in res.get("hits", [])):
        return item.get("expect") != "absent"
    if item.get("expect") == "absent":
        names = _PATTERN_TABLE.findall(item["pattern"])
        return any(n in str(args.get("query", "")).lower() for n in names)
    return False


def causal_path_match(lab: dict, entry: dict) -> bool:
    if not (entry.get("ok") and entry["tool"] == "query_lineage" and lab.get("root_cause_on_graph")):
        return False
    r = entry["result"] or {}
    seen = {n["unique_id"] for n in r.get("nodes", [])} | set(r.get("path") or []) | {r.get("node")}
    return lab["root_cause"] in seen and bool(seen & set(lab["symptom_nodes"]))


def retrieval_match(lab: dict, entry: dict) -> bool:
    if not (entry.get("ok") and entry["tool"] == "retrieve_runbook_or_incident"):
        return False
    return bool({d["doc_id"] for d in entry["result"]["docs"]} & set(lab.get("relevant_doc_ids") or []))


def curated(lab: dict) -> tuple[list[dict], list[dict]]:
    """(root-cause evidence items, distractor evidence items)."""
    return list(lab["evidence"]), [d["evidence"] for d in lab.get("distractors") or [] if d.get("evidence")]


def entry_is_relevant(lab: dict, entry: dict, g) -> bool:
    ev, dis = curated(lab)
    return (any(matches(i, entry, g) for i in ev + dis) or causal_path_match(lab, entry)
            or retrieval_match(lab, entry))


# ----------------------------------------------------------------------------- per case

def _probe_key(entry: dict, g) -> tuple:
    args = entry.get("args") or {}
    comps = frozenset(entry_components(entry, g))
    if not comps:
        return ("exact", entry["tool"], canonical(args))
    return (entry["tool"], args.get("scope"), args.get("template"), args.get("direction"), comps)


def final_diagnosis(row: dict) -> dict:
    d = row.get("diagnosis") or {}
    w = (row.get("extra") or {}).get("withheld")
    return w if d.get("abstain") and w else d


def case_metrics(row: dict, ledger_path: Path, replay: bool = True) -> dict:
    cid = row["case_id"]
    env, lab = case_env(cid), label_json(cid)
    g = env.graph
    entries = Ledger(ledger_path).entries() if ledger_path.exists() else []
    by_id = {e["evidence_id"]: e for e in entries}

    seen_exact, seen_probe = set(), set()
    exact = near = 0
    for e in entries:
        k_exact = (e["tool"], canonical(e.get("args") or {}))
        k_probe = _probe_key(e, g)
        exact += k_exact in seen_exact
        near += k_exact in seen_exact or k_probe in seen_probe
        seen_exact.add(k_exact)
        seen_probe.add(k_probe)
    used = set(final_diagnosis(row).get("cited_evidence") or [])

    ev, _ = curated(lab)
    observed = [any(matches(i, e, g) for e in entries) for i in ev]

    out = {
        "case_id": cid, "calls": len(entries),
        "valid_calls": sum(bool(e.get("valid_tool") and e.get("valid_args")) for e in entries),
        "ok_calls": sum(bool(e.get("ok")) for e in entries),
        "exact_repeats": exact, "near_repeats": near,
        "useful_calls": sum(e["evidence_id"] in used for e in entries),
        "evidence_items": len(ev), "evidence_observed": sum(observed),
        "evidence_recall": sum(observed) / len(ev) if ev else None,
        "cited": 0, "cited_relevant": 0, "cited_verified": 0,
    }
    diag = row.get("diagnosis") or {}
    if not diag.get("abstain"):
        cited = [c for c in diag.get("cited_evidence") or [] if c in by_id]
        out["cited"] = len(cited)
        out["cited_relevant"] = sum(entry_is_relevant(lab, by_id[c], g) for c in cited)
        if replay and cited:
            out["cited_verified"] = _replay(row["config"], env, cid, [by_id[c] for c in cited])
    return out


def _replay(config: str, env: CaseEnv, cid: str, entries: list[dict]) -> int:
    from agent.configs import make_retriever
    from tools.toolbox import ToolBox
    retriever = None
    if any(e["tool"] == "retrieve_runbook_or_incident" for e in entries):
        retriever = make_retriever("4_rerank", env, cid)  # the agents' retrieval tool (D17, D32)
    box = ToolBox(env, None, retriever=retriever)
    return sum(box.replay(e) for e in entries)


# ----------------------------------------------------------------------------- per run

def run_metrics(run_dir: Path, rows: list[dict], replay: bool = True) -> dict | None:
    if not rows or rows[0]["config"] not in LEDGER_CONFIGS:
        return None
    cases = [case_metrics(r, run_dir / "ledgers" / f"{r['case_id']}.jsonl", replay) for r in rows]
    calls = sum(c["calls"] for c in cases)
    cited = sum(c["cited"] for c in cases)
    rec = [c["evidence_recall"] for c in cases if c["evidence_recall"] is not None]

    def rate(k, n):
        return sum(c[k] for c in cases) / n if n else None

    return {
        "cases": len(cases), "calls": calls, "calls_mean": calls / len(cases),
        "valid_call_rate": rate("valid_calls", calls), "ok_call_rate": rate("ok_calls", calls),
        "exact_repeat_rate": rate("exact_repeats", calls), "near_repeat_rate": rate("near_repeats", calls),
        "useful_call_rate": rate("useful_calls", calls),
        "evidence_recall": sum(rec) / len(rec) if rec else None,
        "cited_entries": cited, "cited_precision": rate("cited_relevant", cited),
        "verified_rate": rate("cited_verified", cited) if replay else None,
        "per_case": cases,
    }


# ----------------------------------------------------------------------------- blast radius (D41)

def derived_blast_radius(root_cause: str | None, g) -> set[str] | None:
    """Blast radius of a diagnosed root cause, computed through the lineage graph with the same function the
    labels use (lineage.graph.blast_radius). The model does not generate it. An orchestrator config root is
    off-graph, so its blast radius is empty, as in the labels. None when the root cannot be resolved."""
    from agent.components import ORCHESTRATOR
    from lineage.graph import blast_radius
    root = normalize(root_cause, g) if root_cause else None
    if root is None:
        return None
    return set() if root == ORCHESTRATOR else blast_radius(g, root)


def blast_radius_metrics(rows: list[dict]) -> dict:
    """Exact match and Jaccard overlap of the derived blast radius against the label, over answered cases."""
    per_case = []
    for r in rows:
        d = r.get("diagnosis") or {}
        if d.get("abstain") or not d.get("root_cause"):
            continue
        lab = label_json(r["case_id"])
        derived = derived_blast_radius(d["root_cause"], case_env(r["case_id"]).graph)
        gold = set(lab["blast_radius"])
        if derived is None:
            exact, jac = False, 0.0
        else:
            union = derived | gold
            exact, jac = derived == gold, (len(derived & gold) / len(union) if union else 1.0)
        per_case.append({"case_id": r["case_id"], "exact": exact, "jaccard": jac,
                         "derived": sorted(derived) if derived is not None else None})
    n = len(per_case)
    return {"answered": n,
            "exact_match": sum(c["exact"] for c in per_case) / n if n else None,
            "mean_jaccard": sum(c["jaccard"] for c in per_case) / n if n else None,
            "per_case": per_case}
