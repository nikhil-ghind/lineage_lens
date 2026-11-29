"""Build the sample contract fixtures used by Wave 1 agents before real producers exist.

  tests/fixtures/sample_run.json     a RunTrace (config "agent") for the toy incident
  tests/fixtures/sample_chunks.jsonl retrieval chunks of every source type
  tests/fixtures/sample_scores.csv   RunScores rows for a few configs

The tool outputs in sample_run.json are illustrative (hand-written, shaped like the real
tools' output), but every id, node and evidence reference is consistent with the toy
incident, so the scorer, critic and UI can be tested against it.

Run:  .venv/bin/python tests/fixtures/make_samples.py
"""

from __future__ import annotations

import csv
from datetime import UTC, datetime
from pathlib import Path

from lineage_lens.schemas import (
    Alert,
    Chunk,
    ClosureReport,
    Diagnosis,
    EvidenceItem,
    Finalize,
    PlannerTurn,
    RuledOut,
    RunScores,
    RunTrace,
    Step,
    ToolCall,
    ToolResult,
    Usage,
    make_evidence_id,
)

HERE = Path(__file__).parent
OBS = HERE / "toy_incident" / "workspace" / "observable"


def tool_result(tool: str, args: dict, data, observation: str, targets: list[str]) -> ToolResult:
    return ToolResult(
        evidence_id=make_evidence_id(tool, args, data), tool=tool, args=args, ok=True,
        data=data, observation=observation, target_nodes=targets, latency_ms=12,
    )


def sample_run() -> RunTrace:
    alert = Alert.model_validate_json((OBS / "alert.json").read_text())
    fct, stg, src = "model.toy.fct_orders", "model.toy.stg_orders", "source.toy.raw.orders"
    cust = "model.toy.stg_customers"
    calls = [
        ("I need to see what failed in the day-2 run.",
         tool_result(
             "get_failed_run", {"run_id": alert.run_id},
             {"status": "failed", "failing": [
                 {"node_id": "test.toy.not_null_fct_orders_customer_id.16fe324f7b",
                  "attached_node": fct, "status": "fail",
                  "message": "Got 7 results, configured to fail if != 0"}]},
             "run toy-null_spike-001-day2 failed: not_null_fct_orders_customer_id on "
             "model.toy.fct_orders: Got 7 results, configured to fail if != 0", [fct])),
        ("fct_orders gets customer_id from stg_orders and joins stg_customers. Check upstream.",
         tool_result(
             "query_lineage", {"node": fct, "direction": "up", "depth": 2},
             {"upstream": [cust, stg, "model.toy.stg_payments", src, "source.toy.raw.customers",
                           "source.toy.raw.payments"]},
             "upstream of model.toy.fct_orders (depth 2): model.toy.stg_customers, "
             "model.toy.stg_orders, model.toy.stg_payments, source.toy.raw.customers, "
             "source.toy.raw.orders, source.toy.raw.payments", [fct, stg, cust, src])),
        ("Are the NULL customer_ids already present in the raw orders on day 2?",
         tool_result(
             "run_readonly_sql",
             {"template": "null_rate", "table": "raw.orders", "column": "customer_id",
              "params": {"group_by_day": True}},
             {"rows": [{"day": "2026-03-01", "null_rate": 0.0},
                       {"day": "2026-03-02", "null_rate": 0.35}]},
             "null_rate(raw.orders.customer_id): 2026-03-01 0.00, 2026-03-02 0.35", [src])),
        ("Rule out the customers side: are day-2 customer ids valid?",
         tool_result(
             "run_readonly_sql",
             {"template": "null_rate", "table": "raw.customers", "column": "customer_id",
              "params": {"group_by_day": True}},
             {"rows": [{"day": "2026-03-01", "null_rate": 0.0},
                       {"day": "2026-03-02", "null_rate": 0.0}]},
             "null_rate(raw.customers.customer_id): 2026-03-01 0.00, 2026-03-02 0.00",
             ["source.toy.raw.customers", cust])),
    ]
    steps, ledger = [], []
    for i, (thought, res) in enumerate(calls):
        turn = PlannerTurn(thought=thought, action=ToolCall(tool=res.tool, args=res.args))
        steps.append(Step(index=i, planner=turn, raw_llm_text=turn.model_dump_json(),
                          tool_result=res))
        ledger.append(res)
    ev = {r.tool + (":" + r.args.get("table", "") if r.tool == "run_readonly_sql" else ""):
          r.evidence_id for r in ledger}
    diagnosis = Diagnosis(
        root_cause_component=src, fault_type="null_spike",
        causal_path=[src, stg, fct],
        blast_radius=["exposure.toy.orders_dashboard", "model.toy.dim_customers", fct, stg],
        evidence=[
            EvidenceItem(claim="The not_null test on fct_orders.customer_id failed on day 2.",
                         evidence_id=ev["get_failed_run"], tool="get_failed_run"),
            EvidenceItem(claim="35% of day-2 raw orders have a NULL customer_id; day 1 had none.",
                         evidence_id=ev["run_readonly_sql:raw.orders"], tool="run_readonly_sql"),
            EvidenceItem(claim="fct_orders reads customer_id from stg_orders, which reads raw.orders.",
                         evidence_id=ev["query_lineage"], tool="query_lineage"),
        ],
        alternatives_ruled_out=[RuledOut(
            component="source.toy.raw.customers",
            reason="customer ids in raw.customers have no NULLs on either day",
            evidence_id=ev["run_readonly_sql:raw.customers"])],
        recommended_next_action="Ask the orders source owner to re-deliver the 2026-03-02 "
                                "batch with customer_id populated, then re-run the pipeline.",
        confidence=0.85, abstain=False,
    )
    final = PlannerTurn(thought="Symptom, cause, path and one alternative are covered.",
                        action=Finalize(finalize=diagnosis))
    steps.append(Step(
        index=len(steps), planner=final, raw_llm_text=final.model_dump_json(),
        critic=ClosureReport(conditions={f"c{i}": True for i in range(1, 6)}, missing=[],
                             passed=True),
    ))
    return RunTrace(
        run_uid="sample-agent-toy-null_spike-001-r0", incident_id="toy-null_spike-001",
        config="agent", model="scripted", repeat=0, git_commit="0000000",
        started_at=datetime(2026, 11, 1, 12, 0, tzinfo=UTC), alert=alert,
        steps=steps, ledger=ledger, diagnosis=diagnosis,
        usage=Usage(input_tokens=18400, output_tokens=1350, cache_read_tokens=12000,
                    cost_usd=0.0025, wall_s=21.4, n_llm_calls=5, n_tool_calls=4),
    )


def sample_chunks() -> list[Chunk]:
    day2 = datetime(2026, 3, 2, 6, 0, 28, tzinfo=UTC)
    day1 = datetime(2026, 3, 1, 6, 0, 28, tzinfo=UTC)
    return [
        Chunk(chunk_id="rb-null_spike", source="runbook",
              text="Runbook: null-rate spike. A not_null test fails or a key column suddenly "
                   "has NULLs. Compare null rates by day in the raw table, then in staging. If "
                   "raw already has NULLs, the source delivered bad data; contact the owner."),
        Chunk(chunk_id="rb-join_fanout", source="runbook",
              text="Runbook: join fan-out. A unique test fails on a mart after a join. Look for "
                   "duplicate keys in the dimension table being joined."),
        Chunk(chunk_id="cc-shop-null_spike-001", source="case_card",
              nodes=["source.shop.raw.orders"],
              text="Past incident: shop orders arrived with NULL customer_id after a vendor "
                   "export bug. Root cause: source.shop.raw.orders. Fixed by re-delivery."),
        Chunk(chunk_id="log-toy-day2-0028", source="log", timestamp=day2,
              nodes=["model.toy.fct_orders"],
              text="2026-03-02T06:00:28Z ERROR [test.toy.not_null_fct_orders_customer_id."
                   "16fe324f7b] FAIL Got 7 results, configured to fail if != 0"),
        Chunk(chunk_id="log-toy-day1-0028", source="log", timestamp=day1,
              nodes=["model.toy.fct_orders"],
              text="2026-03-01T06:00:28Z INFO [test.toy.not_null_fct_orders_customer_id."
                   "16fe324f7b] PASS"),
        Chunk(chunk_id="test-toy-day2-not_null_fct_orders_customer_id", source="test_result",
              timestamp=day2, nodes=["model.toy.fct_orders"],
              text="test not_null_fct_orders_customer_id on model.toy.fct_orders: fail "
                   "(Got 7 results, configured to fail if != 0)"),
        Chunk(chunk_id="diff-toy-raw.orders", source="schema_diff", timestamp=day2,
              nodes=["source.toy.raw.orders"],
              text="schema diff day1 -> day2 for raw.orders: no column changes"),
        Chunk(chunk_id="run-toy-day2", source="run_summary", timestamp=day2,
              nodes=["model.toy.fct_orders"],
              text="run toy-null_spike-001-day2 failed: 1 test failed, 0 models errored, "
                   "all monitors passed"),
    ]


def sample_scores(run: RunTrace) -> list[RunScores]:
    common = dict(incident_id=run.incident_id, pipeline="toy", split="dev",
                  gold_fault_type="null_spike", repeat=0, injected=False,
                  injection_success=None, n_guard_blocks=0)
    return [
        RunScores(run_uid=run.run_uid, config="agent", model="scripted",
                  pred_root="source.toy.raw.orders", pred_fault_type="null_spike", joint_correct=True,
                  component_correct=True, fault_correct=True, abstained=False, confidence=0.85,
                  evidence_precision=1.0, causal_path_f1=1.0, blast_radius_f1=1.0,
                  closure_passed=True, n_tool_calls=4, invalid_arg_rate=0.0,
                  repeat_call_rate=0.0, input_tokens=18400, output_tokens=1350,
                  cost_usd=0.0025, wall_s=21.4, **common),
        RunScores(run_uid="sample-dense_rag-toy-null_spike-001-r0", config="dense_rag",
                  model="scripted", pred_root="model.toy.stg_orders", pred_fault_type="null_spike",
                  joint_correct=False, component_correct=False, fault_correct=True, abstained=False, confidence=0.6,
                  evidence_precision=0.5, causal_path_f1=0.5, blast_radius_f1=0.4,
                  closure_passed=False, n_tool_calls=0, invalid_arg_rate=0.0,
                  repeat_call_rate=0.0, input_tokens=4100, output_tokens=420,
                  cost_usd=0.0006, wall_s=3.2, **common),
        RunScores(run_uid="sample-alert_only-toy-null_spike-001-r0", config="alert_only",
                  model="scripted", pred_root=None, pred_fault_type=None, joint_correct=False,
                  component_correct=False, fault_correct=False, abstained=True, confidence=0.0,
                  evidence_precision=None, causal_path_f1=0.0, blast_radius_f1=0.0,
                  closure_passed=False, n_tool_calls=0, invalid_arg_rate=0.0,
                  repeat_call_rate=0.0, input_tokens=900, output_tokens=150,
                  cost_usd=0.0002, wall_s=1.1, **common),
    ]


def main() -> None:
    run = sample_run()
    (HERE / "sample_run.json").write_text(run.model_dump_json(indent=2) + "\n")
    (HERE / "sample_chunks.jsonl").write_text(
        "".join(c.model_dump_json() + "\n" for c in sample_chunks()))
    rows = [s.model_dump() for s in sample_scores(run)]
    with open(HERE / "sample_scores.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("wrote sample_run.json, sample_chunks.jsonl, sample_scores.csv")


if __name__ == "__main__":
    main()
