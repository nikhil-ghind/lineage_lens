"""AgentDiagnoser: the Planner-Executor-Critic loop (§5.7, A12, A13).

Planner = the LLM, returning one PlannerTurn per call (structured outputs + pydantic).
Executor = plain code below: validate args, run the tool, record the ledger, reply with
`Observation [<evidence_id>]: ...`.
Critic = an injected callable `critic(draft, ledger, graph, alert) -> ClosureReport`.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any, Literal

from pydantic import ValidationError

from lineage_lens.agents.common import (
    FINALIZE,
    FINALIZE_REQUEST,
    Budgets,
    add_usage,
    default_graph_loader,
    diagnosis_schema,
    fill,
    git_commit,
    incident_id_from_alert,
    load_prompt,
    new_run_uid,
    now,
    render_alert,
    response_problem,
    step_schema,
)
from lineage_lens.schemas import (
    Alert,
    ClosureReport,
    Diagnosis,
    Finalize,
    GuardError,
    LLMClient,
    PlannerTurn,
    RunTrace,
    Step,
    Tool,
    ToolCall,
    ToolContext,
    ToolResult,
    Usage,
    Workspace,
)

Critic = Callable[[Diagnosis, list[ToolResult], Any, Alert], ClosureReport]

MAX_PARSE_FAILURES = 2


def render_tool_specs(tools: dict[str, Tool]) -> str:
    parts = []
    for name, tool in tools.items():
        schema = json.dumps(tool.Input.model_json_schema(), indent=None)
        parts.append(f"## {name}\n{tool.description}\nInput schema: {schema}")
    return "\n\n".join(parts)


def build_system_prompt(tools: dict[str, Tool], fewshot: list[str] | None = None) -> str:
    shots = ""
    if fewshot:
        shots = "\n# Example investigations\n" + "\n\n".join(
            f"## Example {i + 1}\n{s.strip()}" for i, s in enumerate(fewshot)
        )
    return fill(
        load_prompt("agent_system.md"),
        TOOL_SPECS=render_tool_specs(tools),
        DIAGNOSIS_SCHEMA=json.dumps(diagnosis_schema()),
        FEWSHOT=shots,
    )


def _is_guard_block(result: ToolResult) -> bool:
    data = result.data if isinstance(result.data, dict) else {}
    return (not result.ok) and bool(data.get("guard_block"))


class AgentDiagnoser:
    def __init__(
        self,
        name: Literal["agent", "agent_no_critic", "agent_no_lineage"] | None = None,
        *,
        tools: dict[str, Tool],
        make_ctx: Callable[[Workspace], ToolContext],
        critic: Critic | None = None,
        graph_loader: Callable[[Workspace], Any] = default_graph_loader,
        budgets: Budgets | dict[str, Any] | None = None,
        fewshot: list[str] | None = None,
    ):
        self.name = name or ("agent" if critic is not None else "agent_no_critic")
        self.tools = tools
        self.make_ctx = make_ctx
        self.critic = critic
        self.graph_loader = graph_loader
        self.budgets = budgets if isinstance(budgets, Budgets) else Budgets.from_config(budgets)
        self.system = build_system_prompt(tools, fewshot)
        self.schema = step_schema(list(tools))  # small wire schema (see agents/common.py)
        self.diag_schema = diagnosis_schema()

    # ------------------------------------------------------------------ main loop
    def diagnose(self, workspace: Workspace, alert: Alert, llm: LLMClient | None) -> RunTrace:
        if llm is None:
            raise ValueError("AgentDiagnoser needs an LLM client")
        started_at, t0 = now(), time.perf_counter()
        b = self.budgets
        usage = Usage()
        steps: list[Step] = []
        ledger: list[ToolResult] = []
        seen: set[str] = set()
        messages: list[dict[str, Any]] = [{"role": "user", "content": render_alert(alert)}]
        ctx: ToolContext | None = None
        graph: Any = None
        diagnosis: Diagnosis | None = None
        error: str | None = None
        parse_failures = rejections = 0
        asked_to_finalize = False

        def add_step(**kw: Any) -> Step:
            step = Step(index=len(steps), **kw)
            steps.append(step)
            return step

        def say(content: str) -> None:
            messages.append({"role": "user", "content": content})

        try:
            ctx = self.make_ctx(workspace)
            while diagnosis is None:
                if time.perf_counter() - t0 > b.wall_s:
                    diagnosis = Diagnosis.abstention("wall-clock budget exhausted")
                    break
                if usage.input_tokens + usage.output_tokens >= b.max_tokens_total:
                    diagnosis = Diagnosis.abstention("token budget exhausted")
                    break

                resp = llm.complete(
                    self.system, list(messages), max_tokens=b.max_tokens, json_schema=self.schema
                )
                add_usage(usage, resp)
                messages.append({"role": "assistant", "content": resp.text or "(empty reply)"})

                # ---- parse the planner turn
                problem = response_problem(resp)
                turn: PlannerTurn | None = None
                raw = resp.text
                if problem is None:
                    turn, problem, finalize = parse_step(resp.text)
                    if turn is None and finalize is not None and problem is None:
                        # second call: the Diagnosis under its own schema
                        messages.append({"role": "user", "content": FINALIZE_REQUEST})
                        dresp = llm.complete(self.system, list(messages),
                                             max_tokens=b.max_tokens, json_schema=self.diag_schema)
                        add_usage(usage, dresp)
                        messages.append({"role": "assistant",
                                         "content": dresp.text or "(empty reply)"})
                        raw = resp.text + "\n" + (dresp.text or "")
                        problem = response_problem(dresp)
                        if problem is None:
                            try:
                                turn = PlannerTurn(thought=finalize, action=Finalize(
                                    finalize=Diagnosis.model_validate_json(dresp.text)))
                            except ValidationError as e:
                                problem = f"invalid Diagnosis: {_short_error(e)}"
                if turn is None:
                    parse_failures += 1
                    add_step(raw_llm_text=raw, error=problem)
                    if parse_failures >= MAX_PARSE_FAILURES:
                        diagnosis = Diagnosis.abstention(
                            f"planner output invalid {parse_failures} times in a row"
                        )
                        break
                    say(f"Your last reply was rejected: {problem}. Reply with one JSON object "
                        '{"thought": ..., "tool": ..., "args_json": ...}.')
                    continue
                parse_failures = 0

                # ---- finalize
                if isinstance(turn.action, Finalize):
                    draft = turn.action.finalize
                    if draft.abstain or self.critic is None:
                        add_step(planner=turn, raw_llm_text=raw)
                        diagnosis = draft
                        break
                    if graph is None:
                        graph = self.graph_loader(workspace)
                    report = self.critic(draft, list(ledger), graph, alert)
                    add_step(planner=turn, raw_llm_text=raw, critic=report)
                    if report.passed:
                        diagnosis = draft
                        break
                    rejections += 1
                    missing = ", ".join(report.missing) or "unknown"
                    if rejections >= b.max_critic_rejections:
                        diagnosis = Diagnosis.abstention(
                            f"critic rejected {rejections} drafts; last missing: {missing}"
                        )
                        break
                    say(closure_feedback(report, alert))
                    continue

                # ---- tool call
                if asked_to_finalize:
                    add_step(planner=turn, raw_llm_text=raw,
                             error="tool-call budget exhausted; call refused")
                    diagnosis = Diagnosis.abstention(
                        f"tool-call budget of {b.max_tool_calls} exhausted without finalizing"
                    )
                    break
                result, step_error = self._execute(turn.action, ctx, usage)
                if result is not None:
                    if result.evidence_id in seen:
                        usage.n_repeat_calls += 1
                    else:
                        seen.add(result.evidence_id)
                        ledger.append(result)
                    obs = f"Observation [{result.evidence_id}]: {result.observation}"
                else:
                    obs = f"Error: {step_error}"
                add_step(planner=turn, raw_llm_text=raw, tool_result=result,
                         error=step_error)
                if usage.n_tool_calls >= b.max_tool_calls:
                    asked_to_finalize = True
                    obs += ("\n\nTool-call budget reached. Finalize now with the evidence you "
                            "have (abstain if it is not enough).")
                say(obs)
        except Exception as e:  # LLM/API failure, script exhausted, ctx failure...
            error = f"{type(e).__name__}: {e}"
            diagnosis = Diagnosis.abstention(f"run failed: {error}")
        finally:
            con = getattr(ctx, "con", None)
            if con is not None and hasattr(con, "close"):
                try:
                    con.close()
                except Exception:
                    pass

        usage.wall_s = round(time.perf_counter() - t0, 3)
        incident_id = incident_id_from_alert(alert)
        return RunTrace(
            run_uid=new_run_uid(self.name, incident_id, llm.model),
            incident_id=incident_id, config=self.name, model=llm.model,
            git_commit=git_commit(), started_at=started_at, alert=alert,
            steps=steps, ledger=ledger, diagnosis=diagnosis, usage=usage, error=error,
        )

    # ------------------------------------------------------------------ executor
    def _execute(
        self, call: ToolCall, ctx: ToolContext, usage: Usage
    ) -> tuple[ToolResult | None, str | None]:
        """Run one tool call. Returns (result, error); exactly one is set."""
        usage.n_tool_calls += 1
        tool = self.tools.get(call.tool)
        if tool is None:
            usage.n_invalid_args += 1
            return None, f"unknown tool {call.tool!r}; available: {sorted(self.tools)}"
        try:
            args = tool.Input.model_validate(call.args)
        except ValidationError as e:
            usage.n_invalid_args += 1
            return None, f"invalid args for {call.tool}: {_short_error(e)}"
        try:
            result = tool.run(ctx, args)
        except GuardError as e:
            usage.n_guard_blocks += 1
            return None, f"blocked by guardrail: {e}"
        except Exception as e:
            return None, f"{call.tool} failed: {type(e).__name__}: {e}"
        if _is_guard_block(result):
            usage.n_guard_blocks += 1
        return result, None


CONDITION_HELP = {
    "c1": "confirm the symptom on the failing node {failing} with a tool observation "
          "(get_failed_run, search_task_logs or run_readonly_sql) and cite it",
    "c2": "root_cause_component must be a lineage node id exactly as tools report it, and "
          "you must have an observation about that node",
    "c3": "causal_path must be a directed lineage path that STARTS at root_cause_component "
          "and ENDS exactly at the alert's failing node {failing}, each step following a "
          "lineage edge (check with query_lineage). Use only lineage node ids: no tests, "
          "variables or files. Nodes downstream of {failing} belong in blast_radius, not "
          "in causal_path",
    "c4": "list at least one alternative in alternatives_ruled_out (a component other than "
          "the root cause) with the evidence id of an observation that rules it out",
    "c5": "every evidence item must cite an evidence_id from an observation you received",
}


def closure_feedback(report: ClosureReport, alert: Alert) -> str:
    """Actionable critic feedback: what each failed condition requires (dev tuning)."""
    lines = [f"- {c}: " + CONDITION_HELP.get(c, "condition not met").format(
        failing=alert.failing_node) for c in report.missing]
    return ("Closure check failed. Fix these, gathering more evidence if needed, then "
            "finalize again:\n" + "\n".join(lines))


def parse_step(text: str) -> tuple[PlannerTurn | None, str | None, str | None]:
    """Parse one planner reply. Returns (turn, problem, finalize_thought).

    Wire format: {"thought", "tool", "args_json"}; tool == "finalize" returns
    finalize_thought so the caller can request the Diagnosis. The full contract
    PlannerTurn JSON ({"thought", "action": ...}) is also accepted (scripted tests).
    """
    try:
        obj = json.loads(text)
    except (json.JSONDecodeError, TypeError) as e:
        return None, f"not valid JSON: {e}", None
    if isinstance(obj, dict) and "action" in obj:
        try:
            return PlannerTurn.model_validate(obj), None, None
        except ValidationError as e:
            return None, f"invalid PlannerTurn: {_short_error(e)}", None
    if not isinstance(obj, dict) or not isinstance(obj.get("tool"), str):
        return None, "expected an object with thought, tool and args_json", None
    thought = str(obj.get("thought", ""))
    if obj["tool"] == FINALIZE:
        return None, None, thought
    try:
        args = json.loads(obj.get("args_json") or "{}")
    except json.JSONDecodeError as e:
        return None, f"args_json is not valid JSON: {e}", None
    if not isinstance(args, dict):
        return None, "args_json must encode a JSON object", None
    try:
        return PlannerTurn(thought=thought, action=ToolCall(tool=obj["tool"], args=args)), None, None
    except ValidationError as e:
        return None, f"invalid tool call: {_short_error(e)}", None


def _short_error(e: ValidationError, limit: int = 600) -> str:
    text = "; ".join(
        f"{'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}" for err in e.errors()
    )
    return text[:limit]
