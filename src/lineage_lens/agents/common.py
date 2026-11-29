"""Helpers shared by every LLM diagnoser (agent loop and single-shot baselines)."""

from __future__ import annotations

import json
import re
import subprocess
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lineage_lens.schemas import Alert, Diagnosis, LLMResponse, Usage, Workspace

if TYPE_CHECKING:  # pragma: no cover
    from lineage_lens.lineage.graph import LineageGraph

PROMPTS_DIR = Path(__file__).parent / "prompts"


@dataclass
class Budgets:
    max_tool_calls: int = 15
    max_critic_rejections: int = 2
    max_tokens_total: int = 120_000
    wall_s: float = 300.0
    max_tokens: int = 4000          # per LLM call

    @classmethod
    def from_config(cls, budgets: dict[str, Any] | None = None, llm: dict[str, Any] | None = None) -> "Budgets":
        b = cls(**(budgets or {}))
        if llm and "max_tokens" in llm:
            b.max_tokens = int(llm["max_tokens"])
        return b


@cache
def git_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
            cwd=Path(__file__).parent, timeout=5,
        )
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def incident_id_from_alert(alert: Alert) -> str:
    """run_id is "<incident_id>-day{N}" (docs/workspace_format.md)."""
    return re.sub(r"-day\d+$", "", alert.run_id)


def new_run_uid(config: str, incident_id: str, model: str) -> str:
    return f"{config}-{incident_id}-{model}-{uuid.uuid4().hex[:8]}"


def now() -> datetime:
    return datetime.now(UTC)


def default_graph_loader(workspace: Workspace) -> "LineageGraph":
    from lineage_lens.lineage.graph import LineageGraph

    extras = workspace.lineage_extras_path
    return LineageGraph.from_manifest(workspace.manifest_path, extras if extras.exists() else None)


def load_prompt(name: str) -> str:
    return (PROMPTS_DIR / name).read_text()


def fill(template: str, **values: str) -> str:
    """Replace {{KEY}} markers (avoids clashing with JSON braces)."""
    for key, val in values.items():
        template = template.replace("{{" + key + "}}", val)
    return template


def render_alert(alert: Alert) -> str:
    return "ALERT\n" + json.dumps(alert.model_dump(mode="json"), indent=2)


def diagnosis_schema() -> dict[str, Any]:
    return Diagnosis.model_json_schema()


def add_usage(usage: Usage, resp: LLMResponse) -> None:
    usage.input_tokens += resp.input_tokens
    usage.output_tokens += resp.output_tokens
    usage.cache_read_tokens += resp.cache_read_tokens
    usage.cost_usd += resp.cost_usd
    usage.n_llm_calls += 1


def response_problem(resp: LLMResponse) -> str | None:
    """A reason the response text can't be used, before parsing it."""
    if resp.stop_reason == "refusal":
        return "model refused (stop_reason=refusal)"
    if resp.stop_reason == "max_tokens":
        return "output truncated (stop_reason=max_tokens)"
    return None
