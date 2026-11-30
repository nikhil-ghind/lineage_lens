"""Agent loop with ScriptedLLM, fake tools and a fake critic (all offline)."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from lineage_lens.agents.loop import AgentDiagnoser
from lineage_lens.llm.scripted import ScriptedLLM
from lineage_lens.schemas import (
    Alert,
    ClosureReport,
    Diagnosis,
    RunTrace,
    ToolContext,
    ToolResult,
    Workspace,
    make_evidence_id,
)

ALERT = Alert(
    run_id="toy-null_spike-001-day2", failing_node="model.toy.fct_orders",
    signal="test_failure", message="not_null_fct_orders_customer_id failed",
    timestamp="2026-03-02T06:30:00Z",
)
WS = Workspace(Path("/nonexistent"))


class FakeTool:
    """Returns canned data; target node comes from the `node`/`table` arg."""

    def __init__(self, name: str, input_model: type[BaseModel]):
        self.name = name
        self.Input = input_model
        self.description = f"fake {name}"

    def run(self, ctx: ToolContext, args: BaseModel) -> ToolResult:
        a = args.model_dump()
        data = {"tool": self.name, **a}
        target = a.get("node") or a.get("table") or ALERT.failing_node
        return ToolResult(
            evidence_id=make_evidence_id(self.name, a, data), tool=self.name, args=a, ok=True,
            data=data, observation=f"{self.name} ok for {target}", target_nodes=[target],
        )


class RunIn(BaseModel):
    run_id: str


class NodeIn(BaseModel):
    node: str
    direction: str = "up"
    depth: int = 2


class SqlIn(BaseModel):
    template: str
    table: str


def fake_tools() -> dict[str, FakeTool]:
    return {
        "get_failed_run": FakeTool("get_failed_run", RunIn),
        "query_lineage": FakeTool("query_lineage", NodeIn),
        "run_readonly_sql": FakeTool("run_readonly_sql", SqlIn),
    }


def fake_ctx(ws: Workspace) -> ToolContext:
    return ToolContext(observable_dir=ws.observable, con=None, graph=None, retriever=None)


def passing_critic(draft, ledger, graph, alert) -> ClosureReport:
    return ClosureReport(conditions={f"c{i}": True for i in range(1, 6)}, missing=[], passed=True)


def call(tool: str, **args) -> dict:
    return {"thought": f"call {tool}", "action": {"tool": tool, "args": args}}


def ev_id(tool: str, **args) -> str:
    full = fake_tools()[tool].Input(**args).model_dump()
    return make_evidence_id(tool, full, {"tool": tool, **full})


def final_diagnosis() -> Diagnosis:
    return Diagnosis(
        root_cause_component="source.toy.raw.orders", fault_type="null_spike",
        causal_path=["source.toy.raw.orders", "model.toy.stg_orders", "model.toy.fct_orders"],
        blast_radius=["model.toy.fct_orders"],
        evidence=[{"claim": "test failed", "evidence_id": ev_id("get_failed_run", run_id=ALERT.run_id),
                   "tool": "get_failed_run"}],
        alternatives_ruled_out=[{"component": "source.toy.raw.customers", "reason": "no nulls",
                                 "evidence_id": ev_id("run_readonly_sql", template="null_rate",
                                                      table="source.toy.raw.customers")}],
        recommended_next_action="re-deliver orders", confidence=0.8, abstain=False,
    )


def make_agent(critic=passing_critic) -> AgentDiagnoser:
    return AgentDiagnoser(
        tools=fake_tools(), make_ctx=fake_ctx, critic=critic, graph_loader=lambda ws: None,
    )


def test_scripted_four_step_trace():
    script = [
        call("get_failed_run", run_id=ALERT.run_id),
        call("query_lineage", node="model.toy.fct_orders"),
        call("run_readonly_sql", template="null_rate", table="source.toy.raw.orders"),
        call("run_readonly_sql", template="null_rate", table="source.toy.raw.customers"),
        {"thought": "done", "action": {"finalize": final_diagnosis().model_dump()}},
    ]
    llm = ScriptedLLM(script)
    agent = make_agent()
    assert agent.name == "agent"
    trace = agent.diagnose(WS, ALERT, llm)

    trace = RunTrace.model_validate_json(trace.model_dump_json())  # round-trips
    assert trace.error is None and trace.incident_id == "toy-null_spike-001"
    assert [r.tool for r in trace.ledger] == [
        "get_failed_run", "query_lineage", "run_readonly_sql", "run_readonly_sql"]
    assert trace.ledger[0].evidence_id == ev_id("get_failed_run", run_id=ALERT.run_id)
    assert trace.ledger[3].target_nodes == ["source.toy.raw.customers"]
    assert len(trace.steps) == 5 and trace.steps[-1].critic.passed
    assert trace.diagnosis == final_diagnosis()
    assert trace.usage.n_tool_calls == 4 and trace.usage.n_llm_calls == 5
    assert trace.usage.n_invalid_args == trace.usage.n_repeat_calls == 0
    # observations were fed back with their evidence ids
    last_user = llm.calls[-1]["messages"][-1]["content"]
    assert last_user.startswith(f"Observation [{trace.ledger[3].evidence_id}]:")
    # the planner schema and system prompt describe the tools
    assert "query_lineage" in llm.calls[0]["system"] and llm.calls[0]["json_schema"]


def test_bad_output_does_not_crash():
    script = [
        "not json at all",                                         # parse error 1
        call("drop_table", table="x"),                             # unknown tool: parse error 2
    ]
    trace = make_agent().diagnose(WS, ALERT, ScriptedLLM(script))
    assert trace.diagnosis.abstain and trace.error is None
    assert len(trace.steps) == 2 and all(s.error for s in trace.steps)

    script = [
        "{bad",                                                    # parse error, then retry
        call("search_task_logs", query="null"),                    # valid name, tool not loaded
        call("query_lineage", depth=2),                            # missing required arg
        call("get_failed_run", run_id=ALERT.run_id),
        call("get_failed_run", run_id=ALERT.run_id),               # repeat
        {"thought": "draft", "action": {"finalize": final_diagnosis().model_dump()}},
        {"thought": "draft", "action": {"finalize": final_diagnosis().model_dump()}},
    ]
    rejecting = lambda d, ledger, g, a: ClosureReport(  # noqa: E731
        conditions={"c3": False, "c4": False}, missing=["c3", "c4"], passed=False)
    llm = ScriptedLLM(script)
    trace = make_agent(critic=rejecting).diagnose(WS, ALERT, llm)
    errors = [s.error for s in trace.steps]
    assert "not valid JSON" in errors[0]
    assert "unknown tool" in errors[1] and "invalid args" in errors[2]
    assert trace.usage.n_invalid_args == 2 and trace.usage.n_repeat_calls == 1
    assert len(trace.ledger) == 1
    fb = json.dumps(llm.calls[-1]["messages"][-1])
    assert "Closure check failed" in fb and "- c3:" in fb and "- c4:" in fb
    assert trace.diagnosis.abstain and "critic rejected 2" in trace.diagnosis.recommended_next_action
    assert llm.remaining == 0


def test_wire_format_finalize_makes_a_second_call():
    """Real models use the small wire schema; 'finalize' triggers a Diagnosis call."""
    from lineage_lens.agents.common import step_json

    script = [
        step_json("look at the run", "get_failed_run", {"run_id": ALERT.run_id}),
        step_json("done", "finalize"),
        final_diagnosis().model_dump_json(),
    ]
    llm = ScriptedLLM(script)
    trace = make_agent(critic=None).diagnose(WS, ALERT, llm)
    assert trace.error is None and not trace.diagnosis.abstain
    assert trace.diagnosis == final_diagnosis()
    assert llm.calls[0]["json_schema"]["properties"]["tool"]["enum"][-1] == "finalize"
    assert llm.calls[-1]["json_schema"] == Diagnosis.model_json_schema()
