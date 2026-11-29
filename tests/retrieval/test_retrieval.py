import importlib.util
from pathlib import Path

import pytest

from lineage_lens.retrieval.chunker import chunks_from_workspace
from lineage_lens.retrieval.encoders import HashingEncoder
from lineage_lens.retrieval.hybrid import HybridRetriever
from lineage_lens.retrieval.knowledge import load_knowledge
from lineage_lens.schemas import Chunk, Retriever

ROOT = Path(__file__).parents[2]
FIXTURES = ROOT / "tests" / "fixtures"
INCIDENT_DATE = "2026-03-02"
FAILING = "model.toy.fct_orders"


def _write_knowledge(root: Path) -> Path:
    (root / "runbooks").mkdir(parents=True)
    (root / "case_cards").mkdir()
    (root / "runbooks" / "null_spike.md").write_text(
        "---\nid: rb-null_spike\ntitle: Null-rate spike\nfault_types: [null_spike]\n---\n"
        "A not_null test fails on a key column. Compare null rates by day in the raw table "
        "and staging. If raw already has NULLs the source delivered bad data.\n")
    (root / "runbooks" / "join_fanout.md").write_text(
        "---\nid: rb-join_fanout\ntitle: Join fan-out\nfault_types: [join_fanout]\n---\n"
        "A unique test fails on a mart after a join. Look for duplicate keys in the dimension.\n")
    (root / "case_cards" / "shop-null_spike-001.md").write_text(
        "---\nid: cc-shop-null_spike-001\nincident_id: shop-null_spike-001\npipeline: shop\n"
        "fault_type: null_spike\nroot_cause_component: source.shop.raw.orders\n---\n"
        "Orders arrived with NULL customer_id. Fixed by re-delivery.\n")
    (root / "case_cards" / "rides-api_timeout-001.md").write_text(
        "---\nid: cc-rides-api_timeout-001\nincident_id: rides-api_timeout-001\npipeline: rides\n"
        "fault_type: api_timeout\nroot_cause_component: task.rides.extract_trips\n---\n"
        "Trips extract timed out.\n")
    return root


def test_toy_incident_query_ranks_failing_test_top3(tmp_path, toy_workspace, toy_graph):
    knowledge = load_knowledge(_write_knowledge(tmp_path / "knowledge"))
    assert {c.chunk_id for c in knowledge} == {
        "rb-null_spike", "rb-join_fanout", "cc-shop-null_spike-001"}  # test-split card dropped
    local = chunks_from_workspace(toy_workspace, toy_graph)
    assert all(c.timestamp is not None for c in local)
    retriever = HybridRetriever(local + knowledge, toy_graph, HashingEncoder(), mode="hybrid_lineage")
    assert isinstance(retriever, Retriever)
    hits = retriever.search("customer_id null not_null fct_orders", k=8,
                            failing_node=FAILING, incident_date=INCIDENT_DATE)
    top3 = [h.chunk.chunk_id for h in hits[:3]]
    assert "test-toy-day2-not_null_fct_orders_customer_id" in top3
    assert set(hits[0].scores) == {"dense", "bm25", "lineage", "incident_day", "final"}
    assert sum(not h.on_graph for h in hits) >= 1  # off-graph share kept


@pytest.mark.parametrize("mode", ["dense", "hybrid", "hybrid_lineage"])
def test_indexes_sample_chunks(mode, toy_graph):
    lines = (FIXTURES / "sample_chunks.jsonl").read_text().splitlines()
    chunks = [Chunk.model_validate_json(line) for line in lines if line.strip()]
    retriever = HybridRetriever(chunks, toy_graph, HashingEncoder(), mode=mode)
    hits = retriever.search("not_null customer_id fail fct_orders", k=3,
                            failing_node=FAILING, incident_date=INCIDENT_DATE)
    assert len(hits) == 3
    assert any(h.chunk.source in ("test_result", "log") for h in hits)


def test_lineage_rerank_moves_on_path_above_off_path(toy_graph):
    # model.toy.stg_payments is a direct parent of fct_orders (distance 1, same as
    # stg_orders), so 1/(1+distance) cannot tell them apart; use a farther off-path node.
    assert toy_graph.distance("model.toy.stg_orders", FAILING) == 1
    assert toy_graph.distance("task.toy.extract_payments", FAILING) == 3
    text = "row count dropped sharply after the nightly load"
    chunks = [
        Chunk(chunk_id="off", text=text + " for payments", source="log",
              nodes=["task.toy.extract_payments"]),
        Chunk(chunk_id="on", text=text + " for orders", source="log",
              nodes=["model.toy.stg_orders"]),
        Chunk(chunk_id="rb-a", text="Runbook: permission failure, HTTP 403 on extract", source="runbook"),
        Chunk(chunk_id="rb-b", text="Runbook: duplicate delivery, unique test fails", source="runbook"),
    ]
    query = "row count dropped sharply nightly load"
    kw = {"failing_node": FAILING, "incident_date": INCIDENT_DATE}
    plain = HybridRetriever(chunks, toy_graph, HashingEncoder(), mode="hybrid").search(query, 4, **kw)
    by_id = {h.chunk.chunk_id: h for h in plain}
    assert by_id["off"].scores["final"] >= by_id["on"].scores["final"]  # lexically no better
    ranked = HybridRetriever(chunks, toy_graph, HashingEncoder(), mode="hybrid_lineage").search(
        query, 4, **kw)
    ids = [h.chunk.chunk_id for h in ranked]
    assert ids.index("on") < ids.index("off")
    on = next(h for h in ranked if h.chunk.chunk_id == "on")
    assert on.scores["lineage"] > next(h for h in ranked if h.chunk.chunk_id == "off").scores["lineage"]


def test_check_leakage(tmp_path):
    spec = importlib.util.spec_from_file_location("check_leakage", ROOT / "scripts" / "check_leakage.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    inc = tmp_path / "incidents" / "rides-api_timeout-001"
    inc.mkdir(parents=True)
    (inc / "incident.yaml").write_text(
        "incident_id: rides-api_timeout-001\npipeline: rides\nsplit: test\nfault_type: api_timeout\n"
        "injector: extract_fault\nparams: {mode: timeout}\nseed: 1\n")
    (inc / "gold.yaml").write_text(
        "root_cause_component: task.rides.extract_trips\nfault_type: api_timeout\n"
        "causal_path: [task.rides.extract_trips]\nblast_radius: []\n"
        "reference_fix: {kind: config, description: raise the trips extract timeout}\n")
    knowledge = _write_knowledge(tmp_path / "knowledge")
    clean = load_knowledge(knowledge, incidents_root=tmp_path / "incidents")
    assert mod.check_leakage(clean, tmp_path / "incidents") == []
    everything = load_knowledge(knowledge, split_filter=None)
    assert any("cc-rides-api_timeout-001" in p for p in mod.check_leakage(everything, tmp_path / "incidents"))
    leaky = Chunk(chunk_id="rb-x", text="Check task.rides.extract_trips first.", source="runbook")
    assert mod.check_leakage([leaky], tmp_path / "incidents")
