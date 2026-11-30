"""GeminiClient: an LLMClient for Google's Gemini API (REST `generateContent`, via httpx).

Mirrors ClaudeClient so the same frozen agent can run on a non-Anthropic backbone:
- Structured JSON goes through `generationConfig.responseJsonSchema`.
- Never sends temperature / top_p / top_k.
- `effort` maps to Gemini's `thinkingLevel`; thinking tokens are billed as output.
- Gemini caches repeated prompt prefixes implicitly; cached tokens bill at 0.1x input.
- Every successful response is cached on disk by a sha1 of the request (same as Claude).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

from lineage_lens.llm.claude import (
    CACHE_READ_FACTOR,
    DEFAULT_CACHE_DIR,
    DEFAULT_PRICES,
    load_prices,
    strict_schema,
)
from lineage_lens.schemas import LLMResponse, canonical_json

API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"
THINKING_HEADROOM = 8000  # Gemini counts thinking tokens against maxOutputTokens
_STOP = {"STOP": "end_turn", "MAX_TOKENS": "max_tokens", "SAFETY": "refusal",
         "RECITATION": "refusal", "PROHIBITED_CONTENT": "refusal", "BLOCKLIST": "refusal"}


def gemini_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Pydantic JSON schema -> the subset `responseJsonSchema` accepts."""
    return strict_schema(schema)


class GeminiClient:
    """LLMClient backed by Gemini `generateContent`. `http` may be injected for tests."""

    def __init__(
        self, model: str, *, effort: str | None = "medium",
        prices_path: Path | str = DEFAULT_PRICES,
        cache_dir: Path | str | None = DEFAULT_CACHE_DIR,
        http: Any = None, cache_salt: str = "", timeout_s: float = 180.0, max_retries: int = 4,
    ):
        self.prices = load_prices(prices_path)
        if model not in self.prices:
            raise ValueError(f"unknown model id {model!r}; use one of {sorted(self.prices)}")
        self.model = model
        self.effort = effort
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self.cache_salt = cache_salt
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self._http = http
        self.n_api_calls = 0

    @property
    def http(self) -> Any:
        if self._http is None:
            import httpx

            self._http = httpx.Client(timeout=self.timeout_s)
        return self._http

    # ------------------------------------------------------------------ helpers
    def cache_key(self, system: str, messages: list[dict[str, Any]], max_tokens: int,
                  json_schema: dict[str, Any] | None) -> str:
        payload = {"model": self.model, "system": system, "messages": messages,
                   "max_tokens": max_tokens, "json_schema": json_schema, "effort": self.effort}
        if self.cache_salt:
            payload["salt"] = self.cache_salt
        return hashlib.sha1(canonical_json(payload).encode()).hexdigest()

    def cost(self, input_tokens: int, output_tokens: int, cache_read: int) -> float:
        p = self.prices[self.model]
        return (input_tokens * p["input"] + cache_read * p["input"] * CACHE_READ_FACTOR
                + output_tokens * p["output"]) / 1_000_000

    @staticmethod
    def _text(content: Any) -> str:
        if isinstance(content, str):
            return content
        return "".join(b.get("text", "") for b in content if isinstance(b, dict))

    def build_request(self, system: str, messages: list[dict[str, Any]], max_tokens: int,
                      json_schema: dict[str, Any] | None) -> dict[str, Any]:
        contents = [{"role": "model" if m["role"] == "assistant" else "user",
                     "parts": [{"text": self._text(m["content"])}]} for m in messages]
        gen: dict[str, Any] = {"maxOutputTokens": max_tokens + THINKING_HEADROOM}
        if json_schema is not None:
            gen["responseMimeType"] = "application/json"
            gen["responseJsonSchema"] = gemini_schema(json_schema)
        if self.effort:
            gen["thinkingConfig"] = {"thinkingLevel": self.effort}
        return {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                "generationConfig": gen}

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set (env or .env)")
        url = f"{API_ROOT}/{self.model}:generateContent"
        for attempt in range(self.max_retries + 1):
            r = self.http.post(url, json=body, headers={"x-goog-api-key": key})
            if r.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                time.sleep(2 ** attempt * 2)
                continue
            if r.status_code != 200:
                raise RuntimeError(f"Gemini API {r.status_code}: {r.text[:500]}")
            return r.json()
        raise RuntimeError("unreachable")

    # ------------------------------------------------------------------ API
    def complete(self, system: str, messages: list[dict[str, Any]], *,
                 max_tokens: int = 4000, json_schema: dict[str, Any] | None = None) -> LLMResponse:
        key = self.cache_key(system, messages, max_tokens, json_schema)
        path = self.cache_dir / f"{key}.json" if self.cache_dir else None
        if path is not None and path.exists():
            stored = LLMResponse.model_validate_json(path.read_text())
            return stored.model_copy(update={"cached": True, "latency_ms": 0})

        t0 = time.perf_counter()
        data = self._post(self.build_request(system, messages, max_tokens, json_schema))
        latency_ms = int((time.perf_counter() - t0) * 1000)
        self.n_api_calls += 1

        cand = (data.get("candidates") or [{}])[0]
        finish = cand.get("finishReason") or (
            "SAFETY" if data.get("promptFeedback", {}).get("blockReason") else None)
        stop_reason = _STOP.get(finish, finish)
        parts = cand.get("content", {}).get("parts", [])
        text = "" if stop_reason == "refusal" else "".join(
            p.get("text", "") for p in parts if not p.get("thought"))
        u = data.get("usageMetadata", {})
        prompt = u.get("promptTokenCount", 0) or 0
        cached = u.get("cachedContentTokenCount", 0) or 0
        out = (u.get("candidatesTokenCount", 0) or 0) + (u.get("thoughtsTokenCount", 0) or 0)
        result = LLMResponse(
            text=text, input_tokens=prompt - cached, output_tokens=out, cache_read_tokens=cached,
            latency_ms=latency_ms, cost_usd=self.cost(prompt - cached, out, cached),
            model=self.model, cached=False, stop_reason=stop_reason,
        )
        if path is not None and stop_reason not in ("refusal", "max_tokens"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result.model_dump(mode="json")))
        return result
