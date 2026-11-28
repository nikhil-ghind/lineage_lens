"""Phase 6: closure checker rules, planner/executor/critic loop, budgets, abstention."""

import json
import re

import pytest

from agent import closure_checker as cc
from agent import loop
from agent.loop import MAX_TOOL_CALLS, Agent, run_agent
from benchmark.casework import CASES_DIR
from llm.client import LLMResponse
from tools.env import CaseEnv
from tools.ledger import Ledger
from tools.toolbox import ToolBox

CID = "orders_c05"  # join fan-out in int_order_totals; distractor: comment-only edit elsewhere
ROOT = "model.orders.int_order_totals"
FAILING = "test.orders.unique_int_order_totals_order_id"


@pytest.fixture(autouse=True)
def _seed_off_for_scripted_loops(request, monkeypatch):
    """The scripted loop tests count ledger entries from ev-0001; the D32 seed is tested on its own below.
    Slow tests (real model) keep the seed, as the experiment does."""
    if not request.node.get_closest_marker("slow") and "seed" not in request.node.name:
        monkeypatch.setattr(loop, "SEED_RETRIEVAL", False)


@pytest.fixture
def env():
    return CaseEnv(CASES_DIR / CID / "visible")


def calls(env, tmp_path, specs):
    """Run real tool calls and return the ledger entries."""
    led = Ledger(tmp_path / "l.jsonl")
    box = ToolBox(env, led)
    for tool, args in specs:
        box.call(tool, args)
    return led.entries()


FULL = [
    ("get_failed_run", {}),
    ("query_lineage", {"node": "int_order_totals", "direction": "path", "target": FAILING}),
    ("inspect_schema_config_diff", {"scope": "code"}),
    ("run_readonly_sql", {"template": "duplicate_keys", "params": {"table": "raw.order_items", "column": "order_item_id"}}),
]


def diag(root=ROOT, cited=("ev-0003",), abstain=False):
    return {"abstain": abstain, "root_cause": root, "fault_type": "join_fanout", "confidence": 0.8, "candidates": [],
            "causal_path": [], "cited_evidence": list(cited), "explanation": ""}


def met(results):
    return {r.id: r.met for r in results}


# ---------------------------------------------------------------- deterministic checker, one rule at a time

def test_checker_closes_on_a_complete_ledger(env, tmp_path):
    r = cc.check(diag(), calls(env, tmp_path, FULL), env.graph)
    assert cc.closed(r), [x for x in r if not x.met]


def test_c1_needs_a_failed_run_observation(env, tmp_path):
    assert met(cc.check(diag(), calls(env, tmp_path, FULL[1:]), env.graph))[1] is False


def test_c2_needs_a_resolvable_root(env, tmp_path):
    e = calls(env, tmp_path, FULL)
    assert met(cc.check(diag(root="no_such_model"), e, env.graph))[2] is False
    assert met(cc.check(diag(abstain=True, root=None), e, env.graph))[2] is False


def test_c3_needs_lineage_from_root_to_symptom(env, tmp_path):
    no_lineage = [FULL[0], FULL[2], FULL[3]]
    assert met(cc.check(diag(cited=("ev-0002",)), calls(env, tmp_path, no_lineage), env.graph))[3] is False
    # a lineage walk that does not reach the root does not count either
    wrong = [FULL[0], ("query_lineage", {"node": "dim_customers", "direction": "downstream"}), FULL[2]]
    assert met(cc.check(diag(), calls(env, tmp_path / "w", wrong), env.graph))[3] is False


def test_c3_for_an_orchestrator_root_needs_a_config_change_and_log_hits(tmp_path):
    e6 = CaseEnv(CASES_DIR / "orders_c06" / "visible")
    base = [("get_failed_run", {}), ("inspect_schema_config_diff", {"scope": "config"})]
    d = diag(root="orchestrator.run_config", cited=("ev-0002",))
    assert met(cc.check(d, calls(e6, tmp_path / "a", base), e6.graph))[3] is False
    full = base + [("search_task_logs", {"query": "resolved run_date"})]
    assert met(cc.check(d, calls(e6, tmp_path / "b", full), e6.graph))[3] is True


def test_c4_needs_a_probe_of_another_component(env, tmp_path):
    only_root = [FULL[0], FULL[1], ("inspect_schema_config_diff", {"scope": "code", "target": "int_order_totals"})]
    r = met(cc.check(diag(), calls(env, tmp_path, only_root), env.graph))
    assert r[4] is False and r[3] is True


def test_c5_rejects_missing_unknown_failed_or_off_root_citations(env, tmp_path):
    e = calls(env, tmp_path, FULL + [("query_lineage", {"node": "nope", "direction": "upstream"})])  # ev-0005 errors
    assert met(cc.check(diag(cited=()), e, env.graph))[5] is False
    assert met(cc.check(diag(cited=("ev-0003", "ev-9999")), e, env.graph))[5] is False
    assert met(cc.check(diag(cited=("ev-0003", "ev-0005")), e, env.graph))[5] is False
    assert met(cc.check(diag(cited=("ev-0001",)), e, env.graph))[5] is False  # nothing cited is about the root
    assert met(cc.check(diag(cited=("ev-0003", "doc-not-retrieved")), e, env.graph))[5] is False


# ---------------------------------------------------------------- the loop, with a scripted model

class FakeLLM:
    """Plays every role from a script. Records which role each call was for."""
    model = "fake"

    def __init__(self, plans, args, diagnosis, critic=None):
        self.plans, self.args, self.diagnosis, self.critic = list(plans), args, diagnosis, critic
        self.roles = []

    def chat(self, messages, tools=None, use_cache=True, json_schema=None):
        system = messages[0]["content"]
        if "PLANNER" in system:
            role, out = "planner", (self.plans.pop(0) if self.plans else {"hypotheses": [], "done": True,
                                                                              "next_tool": None, "purpose": ""})
        elif "EXECUTOR" in system:
            role = "executor"
            out = self.args[re.search(r"Tool: (\w+)", messages[1]["content"])[1]]
        elif "CRITIC" in system:
            role, out = "critic", self.critic
        else:
            role, out = "diagnose", self.diagnosis
        self.roles.append(role)
        return LLMResponse(text=json.dumps(out), tool_calls=[], input_tokens=10, output_tokens=5, thinking_tokens=0,
                           model_version="fake", latency_s=0.01)


def plan(tool, done=False):
    return {"hypotheses": [{"component": "int_order_totals", "fault_type": "join_fanout", "status": "open"}],
            "done": done, "next_tool": tool, "purpose": "test"}


ARGS = {t: a for t, a in FULL}


def test_executor_makes_exactly_one_call_per_planner_step(env, tmp_path):
    llm = FakeLLM([plan(t) for t, _ in FULL] + [plan(None, done=True)], ARGS, diag())
    agent = Agent("5b_checker", env, CID, llm, Ledger(tmp_path / "l.jsonl"))
    out = agent.run()
    tool_steps = [t for t in agent.trace if t["tool_call"]]
    assert len(tool_steps) == len(FULL) == len(agent.ledger)
    assert len({t["tool_call"] for t in tool_steps}) == len(tool_steps)
    assert llm.roles.count("executor") == len(FULL)
    assert out["diagnosis"]["root_cause"] == ROOT  # closure held, so it was released


def test_budget_stops_the_loop(env, tmp_path):
    llm = FakeLLM([plan("get_failed_run")] * 50, ARGS, diag())
    agent = Agent("5a_agent", env, CID, llm, Ledger(tmp_path / "l.jsonl"), max_tool_calls=4)
    agent.run()
    assert len(agent.ledger) == 4 and llm.roles.count("diagnose") == 1


def test_checker_abstains_when_closure_fails_at_budget(env, tmp_path):
    llm = FakeLLM([plan("get_failed_run")] * 50, ARGS, diag(cited=("ev-0001",)))
    agent = Agent("5b_checker", env, CID, llm, Ledger(tmp_path / "l.jsonl"), max_tool_calls=3)
    out = agent.run()
    assert out["diagnosis"]["abstain"] and out["withheld"]["root_cause"] == ROOT
    judged = [t["judge"] for t in agent.trace if t["judge"]]
    assert judged and not any(j["release"] for j in judged)


def test_no_critic_releases_the_same_unclosed_diagnosis(env, tmp_path):
    llm = FakeLLM([plan("get_failed_run")] * 50, ARGS, diag(cited=("ev-0001",)))
    out = Agent("5a_agent", env, CID, llm, Ledger(tmp_path / "l.jsonl"), max_tool_calls=3).run()
    assert not out["diagnosis"]["abstain"]


def test_failed_closure_is_fed_back_and_the_planner_probes_again(env, tmp_path):
    # first "done" comes too early (no lineage yet); the checker sends the loop back
    plans = [plan("get_failed_run"), plan("inspect_schema_config_diff"), plan("run_readonly_sql"),
             plan(None, done=True), plan("query_lineage"), plan(None, done=True)]
    args = {**ARGS, "inspect_schema_config_diff": {"scope": "code"}}
    llm = FakeLLM(plans, args, diag(cited=("ev-0002",)))
    agent = Agent("5b_checker", env, CID, llm, Ledger(tmp_path / "l.jsonl"))
    out = agent.run()
    judged = [t["judge"] for t in agent.trace if t["judge"]]
    assert [j["release"] for j in judged] == [False, True]
    assert "C3" in judged[0]["missing"] and not out["diagnosis"]["abstain"]


def test_llm_critic_must_mark_all_five_conditions_met(env, tmp_path):
    four = {"conditions": [{"id": i, "met": i != 4, "reason": ""} for i in range(1, 6)], "missing": "test an alternative"}
    llm = FakeLLM([plan(t) for t, _ in FULL] + [plan(None, done=True)] * 5, ARGS, diag(), critic=four)
    out = Agent("5c_critic", env, CID, llm, Ledger(tmp_path / "l.jsonl")).run()
    assert out["diagnosis"]["abstain"] and llm.roles.count("critic") >= 1
    five = {"conditions": [{"id": i, "met": True, "reason": ""} for i in range(1, 6)], "missing": ""}
    llm = FakeLLM([plan(t) for t, _ in FULL] + [plan(None, done=True)], ARGS, diag(), critic=five)
    assert not Agent("5c_critic", env, CID, llm, Ledger(tmp_path / "m.jsonl")).run()["diagnosis"]["abstain"]


def test_invalid_tool_from_planner_is_logged_not_run(env, tmp_path):
    llm = FakeLLM([plan("drop_table"), plan(None, done=True)], ARGS, diag())
    agent = Agent("5a_agent", env, CID, llm, Ledger(tmp_path / "l.jsonl"))
    agent.run()
    e = agent.ledger.entries()[0]
    assert e["tool"] == "drop_table" and not e["valid_tool"] and not e["ok"]


def test_retrieved_text_reaches_the_planner_fenced(env, tmp_path):
    llm = FakeLLM([plan("retrieve_runbook_or_incident"), plan(None, done=True)],
                  {"retrieve_runbook_or_incident": {"query": "duplicate rows after a join"}}, diag())
    seen = []
    orig = llm.chat

    def spy(messages, **kw):
        seen.append(messages[1]["content"])
        return orig(messages, **kw)

    llm.chat = spy
    Agent("5a_agent", env, CID, llm, Ledger(tmp_path / "l.jsonl")).run()
    assert any('<untrusted source="ev-0001">' in s for s in seen)


@pytest.mark.slow
@pytest.mark.parametrize("config", ["5a_agent", "5b_checker", "5c_critic"])
def test_agent_configs_run_end_to_end_with_qwen(config, tmp_path):
    from llm.client import LLMClient
    llm = LLMClient("ollama", "qwen3.5:9b", thinking=None, timeout_s=300)
    o = run_agent(config, CaseEnv(CASES_DIR / CID / "visible"), CID, llm, Ledger(tmp_path / "l.jsonl"))
    # outcome tool_calls is the ledger length, which includes the seed retrieval outside the budget (D32)
    assert o.valid and 1 <= o.tool_calls <= MAX_TOOL_CALLS + 1


def test_checkpoint_forces_a_judged_diagnosis_and_feedback_uses_the_remaining_budget(env, tmp_path):
    from agent.loop import CHECKPOINT_AT
    llm = FakeLLM([plan("get_failed_run")] * 50, ARGS, diag(cited=("ev-0001",)))
    agent = Agent("5b_checker", env, CID, llm, Ledger(tmp_path / "l.jsonl"))
    agent.run()
    judged = [t["judge"] for t in agent.trace if t["judge"]]
    assert len(judged) == 2 and not any(j["release"] for j in judged)
    first = next(i for i, t in enumerate(agent.trace) if t["judge"])
    assert sum(1 for t in agent.trace[:first] if t["tool_call"]) == CHECKPOINT_AT
    assert len(agent.ledger) == MAX_TOOL_CALLS  # probing continued after the failed checkpoint


def test_executor_sees_the_calls_already_made(env, tmp_path):
    llm = FakeLLM([plan("get_failed_run"), plan("get_failed_run"), plan(None, done=True)], ARGS, diag())
    seen = []
    orig = llm.chat
    llm.chat = lambda messages, **kw: (seen.append(messages[1]["content"]), orig(messages, **kw))[1]
    Agent("5a_agent", env, CID, llm, Ledger(tmp_path / "l.jsonl")).run()
    executor_prompts = [s for s in seen if s.startswith("Tool: ")]
    assert "ev-0001 get_failed_run" in executor_prompts[1]


def test_abstaining_at_the_checkpoint_keeps_probing_in_every_config(env, tmp_path):
    for config in ("5a_agent", "5b_checker"):
        llm = FakeLLM([plan("get_failed_run")] * 50, ARGS, diag(abstain=True, root=None, cited=()))
        agent = Agent(config, env, CID, llm, Ledger(tmp_path / f"{config}.jsonl"))
        out = agent.run()
        assert len(agent.ledger) == MAX_TOOL_CALLS and out["diagnosis"]["abstain"], config


# ---------------------------------------------------------------- D32 seed retrieval

def test_seed_is_config_4_top_k_and_uses_no_budget(env, tmp_path):
    from agent.configs import K, make_retriever
    from retrieval.query import query_from_alert
    llm = FakeLLM([plan("get_failed_run")] * 50, ARGS, diag())
    agent = Agent("5a_agent", env, CID, llm, Ledger(tmp_path / "l.jsonl"), max_tool_calls=4)
    agent.run()
    first = agent.ledger.entries()[0]
    assert first["tool"] == "retrieve_runbook_or_incident" and first["ok"] and agent.trace[0]["step"] == 0
    want = [d["doc_id"] for d in make_retriever("4_rerank", env, CID).search(query_from_alert(env.alert), K)]
    assert [d["doc_id"] for d in first["result"]["docs"]] == want
    assert len(agent.ledger) == 4 + 1 and agent.tool_calls == 4  # the seed is outside the planner budget


def test_seed_documents_are_all_shown_to_the_planner(env, tmp_path):
    llm = FakeLLM([plan(None, done=True)], ARGS, diag())
    seen = []
    orig = llm.chat
    llm.chat = lambda messages, **kw: (seen.append(messages[1]["content"]), orig(messages, **kw))[1]
    agent = Agent("5a_agent", env, CID, llm, Ledger(tmp_path / "l.jsonl"))
    agent.run()
    docs = agent.ledger.entries()[0]["result"]["docs"]
    assert len(docs) == 5 and all(f"doc_id: {d['doc_id']}" in seen[0] for d in docs)
    assert '<untrusted source="ev-0001">' in seen[0]
