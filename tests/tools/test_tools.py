"""Golden outputs of each tool on the toy null-spike incident."""

import dataclasses

from lineage_lens.schemas import Chunk, Hit, Tool, make_evidence_id
from lineage_lens.tools import TOOLS, EvidenceLedger, table_to_node

FCT = "model.toy.fct_orders"
NOT_NULL = "test.toy.not_null_fct_orders_customer_id.16fe324f7b"


def test_registry():
    assert set(TOOLS) == {
        "get_failed_run", "search_task_logs", "query_lineage",
        "inspect_schema_config_diff", "run_readonly_sql", "retrieve_runbook_or_incident",
    }
    for name, tool in TOOLS.items():
        assert isinstance(tool, Tool) and tool.name == name and tool.description


def test_context(ctx, toy_graph):
    assert "customer_id" in ctx.allowed_tables["raw.orders"]
    assert "main.fct_orders" in ctx.allowed_tables
    assert table_to_node(toy_graph, "raw.orders") == "source.toy.raw.orders"
    assert table_to_node(toy_graph, "main.fct_orders") == FCT


def test_get_failed_run(ctx):
    r = TOOLS["get_failed_run"].run(ctx, {"run_id": "toy-null_spike-001-day2"})
    assert r.ok and r.data["status"] == "failed"
    [fail] = r.data["failing_nodes"]
    assert fail["node_id"] == NOT_NULL and fail["status"] == "fail"
    assert fail["attached_node"] == FCT
    assert FCT in r.target_nodes and NOT_NULL in r.target_nodes
    assert r.evidence_id == make_evidence_id(r.tool, r.args, r.data)
    bad = TOOLS["get_failed_run"].run(ctx, {"run_id": "nope"})
    assert not bad.ok and bad.data["guard_block"] is False and "toy-null_spike-001-day2" in bad.observation
    assert not TOOLS["get_failed_run"].run(ctx, {}).ok  # validation error, no raise


def test_search_task_logs(ctx):
    r = TOOLS["search_task_logs"].run(ctx, {"query": "fail"})
    assert r.ok and r.data["total_matches"] == 1
    [hit] = r.data["hits"]
    assert hit["file"] == "logs/dbt_day2.log" and hit["node"] == NOT_NULL
    assert "Got 7 results" in hit["line"]
    assert len(hit["context_before"]) == 2 and len(hit["context_after"]) == 2
    assert FCT in r.target_nodes and "<untrusted>" in r.observation
    r1 = TOOLS["search_task_logs"].run(ctx, {"query": "loaded", "node": "task.toy.extract_orders",
                                             "day": 1})
    assert r1.data["total_matches"] == 1 and r1.target_nodes == ["task.toy.extract_orders"]


def test_query_lineage(ctx):
    r = TOOLS["query_lineage"].run(ctx, {"node": FCT, "direction": "up"})
    up = {n["node_id"] for n in r.data["upstream"]}
    assert r.ok and "model.toy.stg_orders" in up and "source.toy.raw.orders" in up
    assert r.data["downstream"] == []
    assert r.data["blast_radius"] == ["exposure.toy.orders_dashboard"]
    assert NOT_NULL in r.data["tests"]
    bad = TOOLS["query_lineage"].run(ctx, {"node": "model.toy.nope"})
    assert not bad.ok


def test_inspect_schema_config_diff(ctx):
    r = TOOLS["inspect_schema_config_diff"].run(ctx, {})
    assert r.ok
    assert r.data["column_changes"]["tables"] == {}
    assert r.data["sql_diffs"] == {} and r.data["var_changes"] == {}
    [chg] = r.data["change_log"]
    assert chg["kind"] == "docs" and chg["change_id"] == "chg-0001"
    assert "no column changes" in r.observation
    narrowed = TOOLS["inspect_schema_config_diff"].run(ctx, {"node": "source.toy.raw.orders"})
    assert narrowed.ok and narrowed.target_nodes == ["source.toy.raw.orders"]


def test_run_readonly_sql_null_rate_by_day(ctx):
    r = TOOLS["run_readonly_sql"].run(ctx, {
        "template": "null_rate", "table": "raw.orders", "column": "customer_id",
        "params": {"by_day": True}})
    assert r.ok and r.target_nodes == ["source.toy.raw.orders"]
    rates = {row["day"]: row["null_rate"] for row in r.data["rows"]}
    assert rates == {"2026-03-01": 0.0, "2026-03-02": 0.35}
    assert r.data["sql"].startswith("SELECT") and '"raw"."orders"' in r.data["sql"]


def test_run_readonly_sql_other_templates(ctx):
    run = TOOLS["run_readonly_sql"].run
    counts = run(ctx, {"template": "row_count_by_day", "table": "main.fct_orders"})
    assert [row["row_count"] for row in counts.data["rows"]] == [20, 20]
    assert run(ctx, {"template": "duplicate_keys", "table": "raw.orders",
                     "column": "order_id"}).data["rows"] == []
    fresh = run(ctx, {"template": "freshness", "table": "raw.orders"})
    assert fresh.data["rows"][0]["newest"].startswith("2026-03-02T05:00")
    assert len(run(ctx, {"template": "distinct_values", "table": "raw.orders",
                         "column": "status"}).data["rows"]) == 4
    nulls = run(ctx, {"template": "sample_rows", "table": "source.toy.raw.orders",
                      "column": "customer_id", "params": {"is_null": True, "limit": 50}})
    assert len(nulls.data["rows"]) == 7


class FakeRetriever:
    def search(self, query, k, *, failing_node=None, incident_date=None):
        self.seen = (query, k, failing_node, incident_date)
        chunk = Chunk(chunk_id="rb-null_spike", text="Null spike runbook", source="runbook")
        return [Hit(chunk=chunk, scores={"final": 0.9}, on_graph=False)][:k]


def test_retrieve(ctx):
    tool = TOOLS["retrieve_runbook_or_incident"]
    assert not tool.run(ctx, {"query": "null spike"}).ok  # no retriever
    fake = FakeRetriever()
    r = tool.run(dataclasses.replace(ctx, retriever=fake), {"query": "null spike", "k": 3})
    assert r.ok and r.data["hits"][0]["chunk_id"] == "rb-null_spike"
    assert fake.seen == ("null spike", 3, FCT, "2026-03-02")


def test_ledger_dedupes_repeat_calls(ctx):
    ledger = EvidenceLedger()
    a = TOOLS["query_lineage"].run(ctx, {"node": FCT})
    b = TOOLS["query_lineage"].run(ctx, {"node": FCT, "direction": "both", "depth": 2})
    assert ledger.add(a) is True and ledger.add(b) is False
    assert ledger.ids() == [a.evidence_id] and ledger.get(a.evidence_id) is a
    assert ledger.items() == [a]
