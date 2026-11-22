"""Planner, executor and critic loop (configs 5a, 5b, 5c).

    Failed run -> PLANNER -> EXECUTOR -> EVIDENCE LEDGER -> CRITIC -> diagnosis
                     ^_______ closure incomplete, probe again ______|

The four roles are separate LLM calls (or code), so process metrics stay measurable:
  planner   picks the next tool and states its purpose; never writes arguments, never sees raw tools run
  executor  turns one (tool, purpose) into exactly one schema-constrained tool call
  ledger    append-only record of every call (tools.ledger), the only thing the critic reads
  critic    5a: none, the planner's "done" releases the diagnosis
            5b: deterministic closure checker (agent.closure_checker)
            5c: LLM critic judging the same five conditions from the ledger

Budgets: MAX_TOOL_CALLS tool calls and MAX_RELEASE_ATTEMPTS diagnoses per case. When the budget
runs out without closure, 5b and 5c abstain (abstention is a valid output); 5a releases whatever
it has. No fallback forces an answer when closure fails.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from pydantic import ValidationError

from agent import closure_checker, prompts
from agent.schemas import Diagnosis, diagnosis_json_schema
from retrieval.query import query_from_alert
from tools.env import CaseEnv
from tools.ledger import Ledger
from tools.toolbox import TOOLS, ToolBox, _strip_titles, tool_specs

AGENT_CONFIGS = {"5a_agent": None, "5b_checker": "checker", "5c_critic": "llm"}
MAX_TOOL_CALLS = 10
MAX_RELEASE_ATTEMPTS = 3
# If the planner has not asked to diagnose after this many tool calls, a diagnosis is forced once
# (5a releases it; 5b and 5c judge it, and failed conditions are fed back for the remaining calls).
CHECKPOINT_AT = 6
RETRIEVAL_K = 5
SEED_RETRIEVAL = True  # D32: start every agent config from config 4's top-k
STATUSES = ["open", "supported", "ruled_out"]


def _fault_enum() -> list[str]:
    return list(Diagnosis.model_json_schema()["$defs"]["Candidate"]["properties"]["fault_type"]["enum"])


def planner_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "hypotheses": {"type": "array", "maxItems": 5, "items": {
                "type": "object",
                "properties": {"component": {"type": "string"}, "fault_type": {"type": "string", "enum": _fault_enum()},
                               "status": {"type": "string", "enum": STATUSES}},
                "required": ["component", "fault_type", "status"]}},
            "done": {"type": "boolean"},
            "next_tool": {"type": ["string", "null"], "enum": [*TOOLS, None]},
            "purpose": {"type": "string"},
        },
        "required": ["hypotheses", "done", "next_tool", "purpose"],
    }


def executor_schema(tool: str) -> dict:
    return _strip_titles(TOOLS[tool].input.model_json_schema())


def critic_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "conditions": {"type": "array", "minItems": 5, "maxItems": 5, "items": {
                "type": "object",
                "properties": {"id": {"type": "integer"}, "met": {"type": "boolean"}, "reason": {"type": "string"}},
                "required": ["id", "met", "reason"]}},
            "missing": {"type": "string"},
        },
        "required": ["conditions", "missing"],
    }


@dataclass
class Usage:
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cost_usd: float = 0.0
    standalone_cost_usd: float = 0.0
    latency_s: float = 0.0
    standalone_latency_s: float = 0.0
    cached_calls: int = 0
    by_role: dict = field(default_factory=dict)

    def add(self, role: str, resp) -> None:
        self.llm_calls += 1
        self.by_role[role] = self.by_role.get(role, 0) + 1
        self.input_tokens += resp.input_tokens or 0
        self.output_tokens += resp.output_tokens or 0
        self.thinking_tokens += resp.thinking_tokens or 0
        self.cost_usd += resp.cost_usd or 0.0
        self.standalone_cost_usd += getattr(resp, "standalone_cost_usd", None) or 0.0
        self.latency_s += 0.0 if resp.cached else resp.latency_s
        self.standalone_latency_s += resp.latency_s or 0.0
        self.cached_calls += int(resp.cached)


def _json_call(llm, role: str, system: str, user: str, schema: dict, usage: Usage) -> tuple[dict | None, str | None]:
    resp = llm.chat([{"role": "system", "content": system}, {"role": "user", "content": user}], json_schema=schema)
    usage.add(role, resp)
    try:
        return json.loads(resp.text), None
    except json.JSONDecodeError as e:
        return None, f"{role}: invalid JSON ({e})"


class Agent:
    def __init__(self, config: str, env: CaseEnv, case_id: str, llm, ledger: Ledger,
                 max_tool_calls: int = MAX_TOOL_CALLS, max_release_attempts: int = MAX_RELEASE_ATTEMPTS):
        if config not in AGENT_CONFIGS:
            raise ValueError(config)
        self.config, self.critic = config, AGENT_CONFIGS[config]
        self.env, self.llm, self.ledger = env, llm, ledger
        from agent.configs import K, make_retriever  # local import: configs imports nothing from here
        # the same retriever, weights and off-graph share as config 4, so 5a to 5c build on 4
        self.box = ToolBox(env, ledger, retriever=make_retriever("4_rerank", env, case_id))
        self.seed_k = K
        self.n_seed = 0
        self.max_tool_calls, self.max_release_attempts = max_tool_calls, max_release_attempts
        self.checkpoint_at = min(CHECKPOINT_AT, max_tool_calls)
        self.usage = Usage()
        self.hypotheses: list[dict] = []
        self.trace: list[dict] = []  # per-step record of planner, executor and critic decisions
        self.errors: list[str] = []
        self.planner_system = prompts.PLANNER_SYSTEM.replace("{tools}", prompts.tool_catalog(tool_specs()))

    # ---------------------------------------------------------------- roles

    def _context(self, feedback: str | None) -> str:
        return prompts.investigation_prompt(self.env.alert, self.ledger.entries(), self.hypotheses, feedback,
                                            self.max_tool_calls - self.tool_calls)

    @property
    def tool_calls(self) -> int:
        """Planner-chosen calls; the seed retrieval does not use the budget."""
        return len(self.ledger) - self.n_seed

    def seed(self) -> None:
        """D32: the first ledger entry is config 4's top-k for the alert query, before any planning."""
        e = self.box.call("retrieve_runbook_or_incident", {"query": query_from_alert(self.env.alert), "k": self.seed_k},
                          step=0)
        self.n_seed = 1
        self.trace.append({"step": 0, "plan": {"done": False, "next_tool": "retrieve_runbook_or_incident",
                                               "purpose": "seed: config 4 top-k for the alert"},
                           "tool_call": e["evidence_id"], "judge": None})

    def plan(self, feedback: str | None) -> dict | None:
        out, err = _json_call(self.llm, "planner", self.planner_system,
                              self._context(feedback) + "\n\nReturn the planner JSON.", planner_schema(), self.usage)
        if err:
            self.errors.append(err)
            return None
        self.hypotheses = out.get("hypotheses") or self.hypotheses
        return out

    def execute(self, tool: str, purpose: str, step: int) -> dict:
        """Exactly one tool call. An unknown tool is still logged, so tool-validity metrics count it."""
        if tool not in TOOLS:
            return self.box.call(str(tool), {}, step=step)
        names = sorted(d["name"] for _, d in self.env.graph.nodes(data=True) if d["resource_type"] in ("model", "source"))
        done = [f"{e['evidence_id']} {e['tool']}({json.dumps(e['args'], sort_keys=True)})"
                + ("" if e.get("ok") else " -> error") for e in self.ledger.entries()]
        user = (f"Tool: {tool}\nDescription: {TOOLS[tool].description}\nPurpose: {purpose}\n\n"
                f"Pipeline components: {', '.join(names)}\n\n"
                "Calls already made (do not repeat one exactly; its result is already in the ledger):\n"
                + ("\n".join(done) or "(none)") + "\n\n"
                f"Alert:\n{prompts.fence(json.dumps(self.env.alert), 'alert')}\n\nReturn the arguments JSON.")
        args, err = _json_call(self.llm, "executor", prompts.EXECUTOR_SYSTEM, user, executor_schema(tool), self.usage)
        if err:
            self.errors.append(err)
        return self.box.call(tool, args if isinstance(args, dict) else {}, step=step)

    def diagnose(self, feedback: str | None) -> dict | None:
        out, err = _json_call(self.llm, "diagnose", prompts.DIAGNOSE_SYSTEM,
                              self._context(feedback) + "\n\nGive the diagnosis JSON now.", diagnosis_json_schema(),
                              self.usage)
        if err:
            self.errors.append(err)
            return None
        try:
            return Diagnosis.model_validate(out).model_dump()
        except ValidationError as e:
            self.errors.append(f"diagnose: {str(e)[:300]}")
            return None

    def judge(self, diagnosis: dict) -> tuple[bool, list[dict], str]:
        """(release?, condition results, feedback for the planner)."""
        if self.critic is None:
            return True, [], ""
        if self.critic == "checker":
            res = closure_checker.check(diagnosis, self.ledger.entries(), self.env.graph)
            conds = [r.__dict__ for r in res]
            missing = "; ".join(f"C{r.id} {closure_checker.CONDITIONS[r.id]}: {r.reason}" for r in res if not r.met)
            return closure_checker.closed(res), conds, missing
        user = (f"Proposed diagnosis:\n{prompts.fence(json.dumps(diagnosis), 'diagnosis')}\n\n"
                f"Evidence ledger:\n{prompts.render_ledger(self.ledger.entries())}\n\nReturn the critic JSON.")
        out, err = _json_call(self.llm, "critic", prompts.CRITIC_SYSTEM, user, critic_schema(), self.usage)
        if err or not isinstance(out, dict):
            self.errors.append(err or "critic: no output")
            return False, [], "critic output was invalid"
        conds = [c for c in out.get("conditions", []) if isinstance(c, dict)]
        ids = {c.get("id") for c in conds if c.get("met") is True}
        release = ids >= set(closure_checker.CONDITIONS)  # all five must be met; the verdict is not trusted alone
        return release, conds, str(out.get("missing", ""))[:500]

    # ---------------------------------------------------------------- loop

    def run(self) -> dict:
        if SEED_RETRIEVAL and not self.n_seed:
            self.seed()
        feedback, attempts, released, withheld = None, 0, None, None
        step = 0
        while True:
            step += 1
            budget_left = self.max_tool_calls - self.tool_calls
            if budget_left <= 0:
                plan = {"done": True, "next_tool": None, "purpose": "budget"}
            elif attempts == 0 and self.tool_calls >= self.checkpoint_at:
                plan = {"done": True, "next_tool": None, "purpose": "checkpoint"}
            else:
                plan = self.plan(feedback)
            record = {"step": step, "plan": plan, "tool_call": None, "judge": None}
            self.trace.append(record)
            wants_answer = plan is None or plan.get("done") or not plan.get("next_tool")
            if not wants_answer:
                e = self.execute(plan["next_tool"], plan.get("purpose", ""), step)
                record["tool_call"] = e["evidence_id"]
                feedback = None
                continue
            if plan is None and budget_left > 0 and len(self.errors) < 5:
                continue  # planner output was invalid: try again (counts as an LLM call, not a tool call)
            forced = plan is not None and plan.get("purpose") == "checkpoint"
            attempts += 1
            diag = self.diagnose(feedback)
            if diag is None:
                release, conds, missing = False, [], "diagnosis output was invalid"
            elif diag.get("abstain") and forced and self.tool_calls < self.max_tool_calls:
                # abstaining at the forced checkpoint with budget left: keep investigating (every config)
                release, conds = False, []
                missing = ("you abstained at the checkpoint, but tool calls remain; probe what is missing "
                           "(what changed since the last success, and the data of the tables upstream of the failure)")
            elif diag.get("abstain"):
                release, conds, missing = True, [], ""  # the model chose to abstain; nothing to check
            else:
                release, conds, missing = self.judge(diag)
            record["judge"] = {"attempt": attempts, "release": release, "conditions": conds, "missing": missing}
            if release and diag is not None:
                released = diag
                break
            withheld = diag
            out_of_budget = self.tool_calls >= self.max_tool_calls or attempts >= self.max_release_attempts
            if out_of_budget:
                break
            feedback = missing
        if released is None:
            released = Diagnosis(abstain=True, root_cause=None, fault_type=None, confidence=0.0, candidates=[],
                                 causal_path=[], cited_evidence=[],
                                 explanation="Evidence closure not reached within budget.").model_dump()
        return {"diagnosis": released, "withheld": withheld if released.get("abstain") else None,
                "attempts": attempts}


def run_agent(config: str, env: CaseEnv, case_id: str, llm, ledger: Ledger):
    from agent.configs import Outcome  # local import: configs imports nothing from here
    t0 = time.perf_counter()
    agent = Agent(config, env, case_id, llm, ledger)
    result = agent.run()
    u = agent.usage
    entries = ledger.entries()
    return Outcome(
        case_id=case_id, config=config, diagnosis=result["diagnosis"], valid=True,
        error="; ".join(agent.errors)[:1000] or None,
        retrieved=sorted({d["doc_id"] for e in entries if e.get("ok") and e["tool"] == "retrieve_runbook_or_incident"
                          for d in e["result"]["docs"]}),
        input_tokens=u.input_tokens, output_tokens=u.output_tokens, thinking_tokens=u.thinking_tokens,
        latency_s=round(u.latency_s if u.cached_calls < u.llm_calls else time.perf_counter() - t0, 3),
        cost_usd=u.cost_usd, standalone_cost_usd=round(u.standalone_cost_usd, 8),
        standalone_latency_s=round(u.standalone_latency_s, 3), cached=u.cached_calls == u.llm_calls, llm_calls=u.llm_calls, tool_calls=len(entries),
        model_version=getattr(agent.llm, "model", None),
        extra={"withheld": result["withheld"], "attempts": result["attempts"], "trace": agent.trace,
               "llm_calls_by_role": u.by_role, "evidence_ids": [e["evidence_id"] for e in entries]},
    )
