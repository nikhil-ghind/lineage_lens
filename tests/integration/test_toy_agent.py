"""Integration: real tools + real critic + ScriptedLLM agent on the toy incident."""

from __future__ import annotations

from lineage_lens.agents.common import default_graph_loader
from lineage_lens.agents.factories import make_diagnoser, make_tool_context_factory, make_tools
from lineage_lens.eval.loading import load_gold, load_spec
from lineage_lens.eval.metrics import score_run
from lineage_lens.llm.scripted import ScriptedLLM
from lineage_lens.retrieval.encoders import HashingEncoder
from lineage_lens.schemas import Alert, Diagnosis, EvidenceItem, RuledOut, Workspace

from ..conftest import TOY_INCIDENT

WS = Workspace(TOY_INCIDENT / "workspace")
ALERT = Alert.model_validate_json(WS.alert_path.read_text())
CALLS = [
    ("get_failed_run", {"run_id": ALERT.run_id}),
    ("query_lineage", {"node": ALERT.failing_node, "direction": "up", "depth": 3}),
    ("run_readonly_sql", {"template": "null_rate", "table": "raw.orders", "column": "customer_id"}),
    ("run_readonly_sql",
     {"template": "null_rate", "table": "raw.customers", "column": "customer_id"}),
]


def _real_evidence() -> list[str]:
    """Run the scripted calls against the real tools to learn their evidence ids."""
    ctx = make_tool_context_factory(encoder=HashingEncoder())(WS)
    tools = make_tools()
    try:
        results = [tools[name].run(ctx, tools[name].Input.model_validate(args))
                   for name, args in CALLS]
    finally:
        ctx.con.close()
    assert all(r.ok for r in results), [r.observation for r in results]
    return [r.evidence_id for r in results]


def _draft(ev: list[str], with_alternative: bool) -> Diagnosis:
    graph = default_graph_loader(WS)
    return Diagnosis(
        root_cause_component="source.toy.raw.orders", fault_type="null_spike",
        causal_path=["source.toy.raw.orders", "model.toy.stg_orders", "model.toy.fct_orders"],
        blast_radius=graph.blast_radius("source.toy.raw.orders"),
        evidence=[
            EvidenceItem(claim="not_null test on fct_orders.customer_id failed",
                         evidence_id=ev[0], tool="get_failed_run"),
            EvidenceItem(claim="fct_orders reads stg_orders <- raw.orders",
                         evidence_id=ev[1], tool="query_lineage"),
            EvidenceItem(claim="raw.orders.customer_id has nulls",
                         evidence_id=ev[2], tool="run_readonly_sql"),
        ],
        alternatives_ruled_out=[RuledOut(
            component="source.toy.raw.customers", reason="customer_id has no nulls",
            evidence_id=ev[3])] if with_alternative else [],
        recommended_next_action="re-deliver day-2 orders with customer_id populated",
        confidence=0.9, abstain=False,
    )


def _script(finals: list[Diagnosis]) -> list[dict]:
    turns = [{"thought": f"step {i}", "action": {"tool": name, "args": args}}
             for i, (name, args) in enumerate(CALLS)]
    return turns + [{"thought": "done", "action": {"finalize": d.model_dump(mode="json")}}
                    for d in finals]


def _agent():
    return make_diagnoser("agent", {}, encoder=HashingEncoder())


def test_agent_abstains_after_two_critic_rejections():
    ev = _real_evidence()
    bad = _draft(ev, with_alternative=False)          # fails c4 only
    llm = ScriptedLLM(_script([bad, bad]))
    trace = _agent().diagnose(WS, ALERT, llm)
    assert trace.error is None
    assert trace.diagnosis.abstain
    reports = [s.critic for s in trace.steps if s.critic is not None]
    assert len(reports) == 2 and all(r.missing == ["c4"] for r in reports)
    assert llm.remaining == 0


def test_toy_end_to_end_agent_passes_critic_and_scores_correct():
    ev = _real_evidence()
    llm = ScriptedLLM(_script([_draft(ev, with_alternative=True)]))
    trace = _agent().diagnose(WS, ALERT, llm)
    assert trace.error is None and not trace.diagnosis.abstain
    assert [r.evidence_id for r in trace.ledger] == ev
    assert trace.steps[-1].critic is not None and trace.steps[-1].critic.passed

    inc = TOY_INCIDENT / "incident"
    scores = score_run(trace, load_gold(inc), load_spec(inc), default_graph_loader(WS))
    assert scores.joint_correct and scores.closure_passed
    assert scores.causal_path_f1 == 1.0 and scores.blast_radius_f1 == 1.0
