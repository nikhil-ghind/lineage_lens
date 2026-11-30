"""ClaudeClient: the real LLMClient, built on the official `anthropic` SDK (§5.6, A20).

- Structured JSON goes through `output_config.format` (no assistant prefill).
- Never sends temperature / top_p / top_k.
- Prompt caching: `cache_control` on the fixed system prompt.
- Every successful response is cached on disk by a sha1 of the request.
"""

from __future__ import annotations

import copy
import hashlib
import json
import time
from pathlib import Path
from typing import Any

import yaml

from lineage_lens.schemas import LLMResponse, canonical_json

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PRICES = REPO_ROOT / "configs" / "prices_2026-11-29.yaml"
DEFAULT_CACHE_DIR = REPO_ROOT / ".cache" / "llm"

# Models that take no `effort` (and no thinking param) in output_config.
NO_EFFORT_MODELS = {"claude-haiku-4-5"}
CACHE_READ_FACTOR = 0.1     # cache reads bill at 0.1x the input price
CACHE_WRITE_FACTOR = 1.25   # 5-minute cache writes bill at 1.25x the input price

# JSON-schema keywords that structured outputs does not accept; pydantic still checks them.
_UNSUPPORTED_KEYS = {
    "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
    "minLength", "maxLength", "pattern", "minItems", "maxItems", "title",
}


def strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a pydantic JSON schema prepared for structured outputs.

    Adds `additionalProperties: false` to every object that lists properties and
    drops constraint keywords structured outputs rejects (pydantic re-validates them).
    """

    def fix(node: Any) -> Any:
        if isinstance(node, dict):
            out = {}
            for key, val in node.items():
                if key in _UNSUPPORTED_KEYS and not isinstance(val, dict):
                    continue
                if key in ("properties", "$defs", "definitions"):
                    out[key] = {k: fix(v) for k, v in val.items()}
                else:
                    out[key] = fix(val)
            if out.get("type") == "object" and "properties" in out:
                out["additionalProperties"] = False
            return out
        if isinstance(node, list):
            return [fix(v) for v in node]
        return node

    return fix(copy.deepcopy(schema))


def load_prices(path: Path | str = DEFAULT_PRICES) -> dict[str, dict[str, float]]:
    return yaml.safe_load(Path(path).read_text())


class ClaudeClient:
    """LLMClient backed by the Messages API. The SDK client is built lazily."""

    def __init__(
        self, model: str, *, effort: str | None = "medium",
        prices_path: Path | str = DEFAULT_PRICES,
        cache_dir: Path | str | None = DEFAULT_CACHE_DIR,
        client: Any = None,
        cache_salt: str = "",
    ):
        self.prices = load_prices(prices_path)
        if model not in self.prices:
            raise ValueError(f"unknown model id {model!r}; use one of {sorted(self.prices)}")
        self.model = model
        self.effort = None if model in NO_EFFORT_MODELS else effort
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self._client = client
        self.n_api_calls = 0
        # Repeats must be independent samples, not cache hits of repeat 0. A non-empty salt
        # (e.g. "r1") gives a repeat its own cache entries; "" keeps repeat-0 keys unchanged.
        self.cache_salt = cache_salt

    @property
    def client(self) -> Any:
        if self._client is None:
            import anthropic  # imported here so tests never need the package or a key

            self._client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
        return self._client

    # ------------------------------------------------------------------ helpers
    def cache_key(
        self, system: str, messages: list[dict[str, Any]], max_tokens: int,
        json_schema: dict[str, Any] | None,
    ) -> str:
        payload = {
            "model": self.model, "system": system, "messages": messages,
            "max_tokens": max_tokens, "json_schema": json_schema, "effort": self.effort,
        }
        if self.cache_salt:
            payload["salt"] = self.cache_salt
        return hashlib.sha1(canonical_json(payload).encode()).hexdigest()

    def cost(self, input_tokens: int, output_tokens: int, cache_read: int, cache_write: int = 0) -> float:
        p = self.prices[self.model]
        return (
            input_tokens * p["input"]
            + cache_read * p["input"] * CACHE_READ_FACTOR
            + cache_write * p["input"] * CACHE_WRITE_FACTOR
            + output_tokens * p["output"]
        ) / 1_000_000

    def build_request(
        self, system: str, messages: list[dict[str, Any]], max_tokens: int,
        json_schema: dict[str, Any] | None,
    ) -> dict[str, Any]:
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": messages,
        }
        output_config: dict[str, Any] = {}
        if json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": strict_schema(json_schema)}
        if self.effort is not None:
            output_config["effort"] = self.effort
        if output_config:
            request["output_config"] = output_config
        return request

    # ------------------------------------------------------------------ API
    def complete(
        self, system: str, messages: list[dict[str, Any]], *,
        max_tokens: int = 4000, json_schema: dict[str, Any] | None = None,
    ) -> LLMResponse:
        key = self.cache_key(system, messages, max_tokens, json_schema)
        path = self.cache_dir / f"{key}.json" if self.cache_dir else None
        if path is not None and path.exists():
            stored = LLMResponse.model_validate_json(path.read_text())
            return stored.model_copy(update={"cached": True, "latency_ms": 0})

        request = self.build_request(system, messages, max_tokens, json_schema)
        t0 = time.perf_counter()
        resp = self.client.messages.create(**request)
        latency_ms = int((time.perf_counter() - t0) * 1000)
        self.n_api_calls += 1

        stop_reason = getattr(resp, "stop_reason", None)
        text = ""
        if stop_reason != "refusal":
            text = next(
                (b.text for b in resp.content if getattr(b, "type", None) == "text"), ""
            )
        u = resp.usage
        in_tok = getattr(u, "input_tokens", 0) or 0
        out_tok = getattr(u, "output_tokens", 0) or 0
        read_tok = getattr(u, "cache_read_input_tokens", 0) or 0
        write_tok = getattr(u, "cache_creation_input_tokens", 0) or 0
        result = LLMResponse(
            text=text,
            input_tokens=in_tok + write_tok,
            output_tokens=out_tok,
            cache_read_tokens=read_tok,
            latency_ms=latency_ms,
            cost_usd=self.cost(in_tok, out_tok, read_tok, write_tok),
            model=self.model,
            cached=False,
            stop_reason=stop_reason,
        )
        # Only cache complete answers; refusals and truncations are retried by callers.
        if path is not None and stop_reason not in ("refusal", "max_tokens"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result.model_dump(mode="json")))
        return result
