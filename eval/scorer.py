"""Score diagnoses against hidden labels. Works on any predictions file, whoever produced it.

Each prediction row needs: case_id, config, diagnosis (or null), valid, and optionally
retrieved, input/output tokens, latency_s, cost_usd, llm_calls, tool_calls.

Outcome metrics (abstentions and invalid outputs count as wrong):
  joint_top1   root cause component AND fault type correct
  joint_top3   correct pair among the top 3 hypotheses
  component_top1, fault_type_acc, fault_type_macro_f1 (6 classes; abstain predicts "none")
  coverage (answered share) and selective_accuracy (joint_top1 among answered)
Retrieval (single-call configs): recall@k and precision@k against the relevance labels,
  root_doc_hit (the root cause's own document was retrieved)
Evidence: cited_precision (cited documents that are relevant), citation_validity (cited ids were
  actually retrieved or logged)
Cost: tokens, latency, dollars, model and tool calls
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

from benchmark.build_corpus import ORCHESTRATOR_DOC, component_id
from benchmark.casework import CASES_DIR, load_label
from benchmark.label import FAULT_TYPES
from lineage.graph import load_graph, resolve

OFF_GRAPH = "orchestrator.run_config"
_CONFIG_WORDS = ("orchestrator", "run_config", "run config", "dag config", "ingest_tables", "run_date_offset")


@lru_cache(maxsize=64)
def case_graph(case_id: str):
    return load_graph(CASES_DIR / case_id / "visible" / "manifest.json")


def normalize_component(name: str | None, g) -> str | None:
    """Map a predicted component name to a unique_id (or the off-graph name). None if unresolvable."""
    if not name:
        return None
    s = str(name).strip().strip("`'\" ")
    if any(w in s.lower() for w in _CONFIG_WORDS):
        return OFF_GRAPH
    candidates = [s, s.split(".", 1)[1] if s.startswith(("main.", "dev.")) else None]
    if "." not in s:
        candidates.append(f"raw.{s}")
    for c in candidates:
        if not c:
            continue
        try:
            return resolve(g, c)
        except KeyError:
            continue
    return None


def _pairs(diag: dict) -> list[tuple[str | None, str | None]]:
    out = [(diag.get("root_cause"), diag.get("fault_type"))]
    out += [(c["component"], c["fault_type"]) for c in diag.get("candidates", [])]
    seen, uniq = set(), []
    for p in out:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq[:3]


def score_case(row: dict) -> dict:
    label = load_label(CASES_DIR / row["case_id"])
    g = case_graph(row["case_id"])
    diag = row.get("diagnosis")
    answered = bool(row.get("valid")) and diag is not None and not diag.get("abstain")
    truth = (label.root_cause, label.fault_type)
    pred_comp = normalize_component(diag.get("root_cause"), g) if answered else None
    pred_fault = diag.get("fault_type") if answered else None
    top3 = [(normalize_component(c, g), f) for c, f in _pairs(diag)] if answered else []
    relevant = set(label.relevant_doc_ids)
    root_doc = component_id(label.topology, label.root_cause) if label.root_cause_on_graph else ORCHESTRATOR_DOC
    retrieved = row.get("retrieved") or []
    cited = (diag or {}).get("cited_evidence") or []
    out = {
        "case_id": row["case_id"], "fault_type": label.fault_type, "answered": answered,
        "component_ok": pred_comp == label.root_cause, "fault_ok": pred_fault == label.fault_type,
        "joint_top1": (pred_comp, pred_fault) == truth, "joint_top3": truth in top3,
        "pred_component": pred_comp, "pred_fault": pred_fault, "valid": bool(row.get("valid")),
    }
    if retrieved:
        hit = set(retrieved) & relevant
        out.update(recall_at_k=len(hit) / len(relevant), precision_at_k=len(hit) / len(retrieved),
                   root_doc_hit=root_doc in retrieved)
    if cited:
        allowed = set(retrieved) | set(row.get("evidence_ids") or (row.get("extra") or {}).get("evidence_ids") or [])
        out.update(cited_precision=len(set(cited) & relevant) / len(cited),
                   citation_validity=len(set(cited) & allowed) / len(cited))
    return out


def macro_f1(truth: list[str], pred: list[str], classes) -> float:
    f1s = []
    for c in classes:
        tp = sum(t == c and p == c for t, p in zip(truth, pred))
        fp = sum(t != c and p == c for t, p in zip(truth, pred))
        fn = sum(t == c and p != c for t, p in zip(truth, pred))
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1s.append(2 * prec * rec / (prec + rec) if prec + rec else 0.0)
    return sum(f1s) / len(f1s)


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


# Configs whose retrieved list is the retriever's fixed top-k. An agent's retrieved list is whatever
# its retrieval tool calls returned (often nothing), so top-k recall is not defined for it; agents
# report how often they retrieved instead, and their recall stays per case only.
TOPK_CONFIGS = {"2_dense", "3_hybrid", "4_rerank"}


def score(rows: list[dict]) -> dict:
    cases = [score_case(r) for r in rows]
    topk = [c for c, r in zip(cases, rows) if r.get("config") in TOPK_CONFIGS]
    n = len(cases)
    answered = [c for c in cases if c["answered"]]
    truth = [c["fault_type"] for c in cases]
    pred = [c["pred_fault"] or "none" for c in cases]
    by_type = defaultdict(list)
    for c in cases:
        by_type[c["fault_type"]].append(c["joint_top1"])
    summary = {
        "n": n,
        "joint_top1": _mean([c["joint_top1"] for c in cases]),
        "joint_top3": _mean([c["joint_top3"] for c in cases]),
        "component_top1": _mean([c["component_ok"] for c in cases]),
        "fault_type_acc": _mean([c["fault_ok"] for c in cases]),
        "fault_type_macro_f1": macro_f1(truth, pred, FAULT_TYPES),
        "coverage": len(answered) / n if n else None,
        "selective_accuracy": _mean([c["joint_top1"] for c in answered]),
        "valid_output_rate": _mean([c["valid"] for c in cases]),
        "recall_at_k": _mean([c.get("recall_at_k") for c in topk]),
        "precision_at_k": _mean([c.get("precision_at_k") for c in topk]),
        "root_doc_hit": _mean([c.get("root_doc_hit") for c in topk]),
        "retrieval_used_rate": _mean([bool(r.get("retrieved")) for r in rows]),
        "cited_precision": _mean([c.get("cited_precision") for c in cases]),
        "citation_validity": _mean([c.get("citation_validity") for c in cases]),
        "joint_top1_by_fault_type": {t: _mean(v) for t, v in sorted(by_type.items())},
        "input_tokens_mean": _mean([r.get("input_tokens") for r in rows]),
        "output_tokens_mean": _mean([r.get("output_tokens") for r in rows]),
        "latency_s_mean": _mean([r.get("latency_s") for r in rows]),
        "cost_usd_total": sum(r.get("cost_usd") or 0 for r in rows),
        # per-case cost and latency as if every call ran uncached (use these to compare configs)
        "standalone_cost_usd_mean": _mean([r.get("standalone_cost_usd") for r in rows]),
        "standalone_latency_s_mean": _mean([r.get("standalone_latency_s") for r in rows]),
        "llm_calls_mean": _mean([r.get("llm_calls") for r in rows]),
        "tool_calls_mean": _mean([r.get("tool_calls") for r in rows]),
        "configs": dict(Counter(r["config"] for r in rows)),
    }
    return {"summary": summary, "cases": cases}


def score_file(path: Path) -> dict:
    rows = [json.loads(l) for l in Path(path).read_text().splitlines() if l.strip()]
    return score(rows)
