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

from pydantic import BaseModel, ValidationError, create_model

from lineage_lens.agents.common import (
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


def planner_schema(tools: dict[str, Tool]) -> dict[str, Any]:
    """PlannerTurn schema with `action` narrowed to the given tools' real input schemas.

    The contract's ToolCall.args is a free-form dict, which structured outputs can't
    constrain; a per-tool union lets the API enforce argument shapes. The response is
    still validated with the contract's PlannerTurn.
    """
    variants: list[type[BaseModel]] = []
    for name, tool in tools.items():
        variants.append(
            create_model(f"Call_{name}", tool=(Literal[name], ...), args=(tool.Input, ...))
        )
    variants.append(Finalize)
    if len(variants) == 1:
        action_type: Any = Finalize
    else:
        action_type = variants[0]
        for v in variants[1:]:
            action_type = action_type | v
    model = create_model("PlannerTurnSchema", thought=(str, ...), action=(action_type, ...))
    return model.model_json_schema()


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
        name: Literal["agent", "agent_no_critic"] | None = None,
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
        self.schema = planner_schema(tools)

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
                if problem is None:
                    try:
                        turn = PlannerTurn.model_validate_json(resp.text)
                    except ValidationError as e:
                        problem = f"invalid PlannerTurn: {_short_error(e)}"
                if turn is None:
                    parse_failures += 1
                    add_step(raw_llm_text=resp.text, error=problem)
                    if parse_failures >= MAX_PARSE_FAILURES:
                        diagnosis = Diagnosis.abstention(
                            f"planner output invalid {parse_failures} times in a row"
                        )
                        break
                    say(f"Your last reply was rejected: {problem}. "
                        "Reply with one JSON object in the PlannerTurn format.")
                    continue
                parse_failures = 0

                # ---- finalize
                if isinstance(turn.action, Finalize):
                    draft = turn.action.finalize
                    if draft.abstain or self.critic is None:
                        add_step(planner=turn, raw_llm_text=resp.text)
                        diagnosis = draft
                        break
                    if graph is None:
                        graph = self.graph_loader(workspace)
                    report = self.critic(draft, list(ledger), graph, alert)
                    add_step(planner=turn, raw_llm_text=resp.text, critic=report)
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
                    say(f"Closure failed: missing {missing}. Gather the missing evidence, "
                        "then finalize again.")
                    continue

                # ---- tool call
                if asked_to_finalize:
                    add_step(planner=turn, raw_llm_text=resp.text,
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
                add_step(planner=turn, raw_llm_text=resp.text, tool_result=result,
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


def _short_error(e: ValidationError, limit: int = 600) -> str:
    text = "; ".join(
        f"{'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}" for err in e.errors()
    )
    return text[:limit]
