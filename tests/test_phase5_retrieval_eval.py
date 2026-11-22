"""Phase 5: retrieval (BM25, dense, lineage/temporal reranking), scorer, heuristic baseline, harness."""

import json

import pytest

from benchmark.casework import CASES_DIR, load_label
from eval.scorer import normalize_component, score, score_case, case_graph
from retrieval.bm25 import BM25Index
from retrieval.corpus import load_docs, tokenize
from retrieval.hybrid import MAX_INCIDENTS, WEIGHTS_PATH, Retriever, Weights, cap_incidents, select_top
from retrieval.query import query_from_alert
from retrieval.signals import ORCHESTRATOR, CaseSignals
from tools.env import CaseEnv

DOCS = load_docs()


def env(cid):
    return CaseEnv(CASES_DIR / cid / "visible")


# ---------------------------------------------------------------- lexical layer

def test_tokenizer_keeps_identifiers_whole_and_split():
    toks = tokenize("Binder Error on raw.payments in stg_payments")
    assert {"raw.payments", "raw", "payments", "stg_payments", "stg", "binder"} <= set(toks)


def test_bm25_ranks_an_exact_identifier_match_first():
    prose = ["generic runbook prose about failures", "how to triage a failed run", "checking freshness",
             "notes on retries and owners"]
    docs = [{"doc_id": f"p{i}", "title": "x", "text": t} for i, t in enumerate(prose)]
    docs.append({"doc_id": "hit", "title": "y", "text": "stg_payments selects from raw.payments"})
    s = BM25Index(docs).scores("stg_payments")
    assert s.argmax() == len(docs) - 1 and s[-1] > 0


# ---------------------------------------------------------------- selection rules

def test_select_top_keeps_the_off_graph_share():
    on_graph = [True] * 6 + [False, False]
    top = select_top(list(range(8, 0, -1)), on_graph, k=5, off_graph_slots=2)
    assert len(top) == 5 and sum(not on_graph[i] for i in top) == 2


def test_cap_incidents_keeps_only_the_best_card():
    kinds = ["incident", "runbook", "incident", "component", "incident"]
    assert cap_incidents(kinds, 1) == [0, 1, 3]


@pytest.mark.parametrize("mode", ["dense", "hybrid", "rerank"])
def test_every_mode_returns_at_most_one_incident_and_never_the_own_card(mode):
    for cid in ("orders_c04", "orders_c06", "orders_c07"):
        e = env(cid)
        r = Retriever(mode, Weights(0.5, 0.5, 0.5, 0.5), env=e, exclude_case=cid)
        got = r.top(query_from_alert(e.alert), 5)
        assert sum(x.doc["kind"] == "incident" for x in got) <= MAX_INCIDENTS
        assert all((x.doc.get("meta") or {}).get("source_case") != cid for x in got)


# ---------------------------------------------------------------- lineage and temporal signals

def test_test_nodes_never_get_lineage_credit():
    s = CaseSignals(env("orders_c04"))
    for d in DOCS:
        node = (d.get("meta") or {}).get("node", "")
        if node.startswith("test.orders."):
            assert s.lineage_proximity(d) == 0.0


def test_changed_set_sees_the_fault_and_the_distractors():
    s = CaseSignals(env("orders_c05"))
    assert "model.orders.int_order_totals" in s.changed  # the fault
    label = load_label(CASES_DIR / "orders_c05")
    for d in label.distractors:
        if d.kind in ("model_comment", "raw_add_column", "config_change"):
            assert d.target in s.changed, d.target  # distractors are visible changes too
    assert ORCHESTRATOR in CaseSignals(env("orders_c06")).changed


def test_lineage_term_lifts_the_root_cause_doc():
    """On a case where the root-cause component is upstream of the failure, adding the lineage
    term must rank its component doc higher than hybrid alone."""
    cid = "orders_c08"
    e = env(cid)
    label = load_label(CASES_DIR / cid)
    from benchmark.build_corpus import component_id
    target = component_id("orders", label.root_cause)
    q = query_from_alert(e.alert)

    def rank(w):
        ids = [x.doc["doc_id"] for x in Retriever("rerank", w, env=e, exclude_case=cid).rank(q)]
        return ids.index(target)

    assert rank(Weights(1, 0, 1, 0)) < rank(Weights(1, 0, 0, 0))


def test_weights_were_tuned_on_dev_only():
    w = json.loads(WEIGHTS_PATH.read_text())
    from benchmark.build_corpus import load_splits
    assert w["tuned_on"] == "dev" and set(w["dev_cases"]) == set(load_splits()["dev"])
    assert w.get("max_incidents", MAX_INCIDENTS) == MAX_INCIDENTS


# ---------------------------------------------------------------- scorer on hand-made predictions

def _row(cid, root, fault, candidates=(), abstain=False, retrieved=()):
    diag = {"abstain": abstain, "root_cause": root, "fault_type": fault, "confidence": 0.5,
            "candidates": [{"component": c, "fault_type": f, "confidence": 0.1} for c, f in candidates],
            "causal_path": [], "cited_evidence": [], "explanation": ""}
    return {"case_id": cid, "config": "test", "diagnosis": diag, "valid": True, "retrieved": list(retrieved)}


def test_component_normalization():
    g = case_graph("orders_c01")
    assert normalize_component("raw.payments", g) == "source.orders.raw.payments"
    assert normalize_component("payments", g) == "source.orders.raw.payments"
    assert normalize_component("main.stg_payments", g) == "model.orders.stg_payments"
    assert normalize_component("the orchestrator run config", g) == ORCHESTRATOR
    assert normalize_component("no_such_thing", g) is None


def test_scorer_known_values():
    l1, l6 = load_label(CASES_DIR / "orders_c01"), load_label(CASES_DIR / "orders_c06")
    right = _row("orders_c01", l1.root_cause, l1.fault_type)
    second = _row("orders_c06", "raw.orders", "late_partition", candidates=[(ORCHESTRATOR, l6.fault_type)])
    abstain = _row("orders_c04", None, None, abstain=True)
    s = score([right, second, abstain])["summary"]
    assert s["joint_top1"] == pytest.approx(1 / 3)
    assert s["joint_top3"] == pytest.approx(2 / 3)
    assert s["coverage"] == pytest.approx(2 / 3)
    assert s["selective_accuracy"] == pytest.approx(1 / 2)


def test_scorer_retrieval_recall():
    l = load_label(CASES_DIR / "orders_c01")
    rel = list(l.relevant_doc_ids)
    c = score_case(_row("orders_c01", None, None, abstain=True, retrieved=rel[:1] + ["not-relevant"]))
    assert c["recall_at_k"] == pytest.approx(1 / len(rel)) and c["precision_at_k"] == pytest.approx(0.5)


# ---------------------------------------------------------------- baseline and harness

def test_baseline_runs_on_a_dev_case_and_the_scorer_reads_its_file(tmp_path):
    from eval.run import run
    from eval.scorer import score_file
    out = run("0_baseline", ["orders_c05"], None, out_root=tmp_path, tag="t")
    cfg = json.loads((out / "config.json").read_text())
    assert cfg["config"] == "0_baseline" and "corpus_hash" in json.dumps(cfg)
    rows = [json.loads(l) for l in (out / "outcomes.jsonl").read_text().splitlines()]
    assert rows[0]["valid"] and (out / "ledgers" / "orders_c05.jsonl").exists()
    assert score_file(out / "outcomes.jsonl")["summary"]["n"] == 1


@pytest.mark.slow
def test_single_call_configs_give_valid_json_with_qwen():
    """Needs a local Ollama with qwen3.5:9b. Results are cached by prompt hash."""
    from agent.configs import SINGLE_CALL, run_single_call
    from llm.client import LLMClient
    llm = LLMClient("ollama", "qwen3.5:9b", thinking=None, timeout_s=300)
    for config in SINGLE_CALL:
        o = run_single_call(config, env("orders_c01"), "orders_c01", llm)
        assert o.valid, (config, o.error)


def test_agent_retrieval_does_not_enter_topk_recall():
    l = load_label(CASES_DIR / "orders_c01")
    rel = list(l.relevant_doc_ids)
    agent = [dict(_row("orders_c01", None, None, abstain=True, retrieved=["not-relevant"]), config="5b_checker"),
             dict(_row("orders_c02", None, None, abstain=True), config="5b_checker")]
    s = score(agent)["summary"]
    assert s["recall_at_k"] is None and s["root_doc_hit"] is None and s["retrieval_used_rate"] == 0.5
    single = dict(_row("orders_c01", None, None, abstain=True, retrieved=rel[:1]), config="4_rerank")
    assert score([single])["summary"]["recall_at_k"] == pytest.approx(1 / len(rel))
