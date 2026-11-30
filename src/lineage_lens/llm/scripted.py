"""ScriptedLLM: replays pre-written responses so every test runs offline (§5.6)."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel

from lineage_lens.schemas import LLMResponse


class ScriptExhausted(RuntimeError):
    pass


class ScriptedLLM:
    """Returns the scripted responses in order and records every call it receives.

    Items may be strings, dicts (serialized to JSON) or pydantic models.
    """

    def __init__(self, responses: list[str | dict[str, Any] | BaseModel], model: str = "scripted"):
        self.model = model
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def complete(
        self, system: str, messages: list[dict[str, Any]], *,
        max_tokens: int = 4000, json_schema: dict[str, Any] | None = None,
    ) -> LLMResponse:
        self.calls.append(
            {"system": system, "messages": messages, "max_tokens": max_tokens,
             "json_schema": json_schema}
        )
        if not self._responses:
            raise ScriptExhausted(f"ScriptedLLM ran out after {len(self.calls) - 1} responses")
        item = self._responses.pop(0)
        if isinstance(item, BaseModel):
            text = item.model_dump_json()
        elif isinstance(item, dict):
            text = json.dumps(item)
        else:
            text = item
        return LLMResponse(text=text, model=self.model, stop_reason="end_turn")

    @property
    def remaining(self) -> int:
        return len(self._responses)
