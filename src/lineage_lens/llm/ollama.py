"""OllamaClient: a local open-weight backbone (Qwen3.5-9B) behind the same LLMClient protocol.

Added after the freeze (frozen-v1) for the backbone comparison only. The agent, prompts,
schemas, critic and budgets are unchanged; this file only lets them talk to a local model.

- Calls Ollama's `/api/chat` over plain HTTP (httpx is already a dependency).
- Structured JSON goes through Ollama's `format` field, with the same `strict_schema()` the
  Claude client sends, so every backbone gets the identical schema.
- Never sends temperature / top_p / top_k (the model's own defaults apply, as for Claude
  and Gemini). A fixed seed makes reruns reproducible; a per-repeat salt changes it.
- `num_ctx` is always set: Ollama's default window silently keeps only the tail of a long
  prompt (found on the lineage_lens branch, 2026-11-20). A prompt that comes back with far
  fewer counted tokens than were sent raises `ContextTruncated` instead of being scored.
- Thinking ("effort" set) is on; thinking tokens count against `num_predict`, so the reply
  budget gets the same headroom the Gemini client uses.
- Local inference costs nothing: `cost_usd` is always 0.
- Every complete response is cached on disk by a sha1 of the request, like the other clients.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

from lineage_lens.llm.claude import DEFAULT_CACHE_DIR, strict_schema
from lineage_lens.schemas import LLMResponse, canonical_json

DEFAULT_HOST = "http://localhost:11434"
NUM_CTX = 32768             # well above the largest agent prompt (~15k tokens)
THINKING_HEADROOM = 8000    # thinking tokens count against num_predict
BASE_SEED = 258
_STOP = {"stop": "end_turn", "length": "max_tokens"}


class ContextTruncated(RuntimeError):
    """Ollama counted far fewer prompt tokens than were sent: part of the prompt was dropped."""


class OllamaClient:
    """LLMClient backed by a local Ollama server. `http` may be injected for tests."""

    def __init__(
        self, model: str, *, effort: str | None = "medium",
        cache_dir: Path | str | None = DEFAULT_CACHE_DIR, http: Any = None,
        cache_salt: str = "", host: str | None = None, num_ctx: int = NUM_CTX,
        timeout_s: float = 900.0,
    ):
        self.model = model
        self.effort = effort
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self.cache_salt = cache_salt
        self.host = (host or os.environ.get("OLLAMA_HOST") or DEFAULT_HOST).rstrip("/")
        self.num_ctx = num_ctx
        self.timeout_s = timeout_s
        self._http = http
        self.n_api_calls = 0
        # Repeat r gets its own seed, so repeats are independent samples.
        self.seed = BASE_SEED + int(hashlib.sha1(cache_salt.encode()).hexdigest(), 16) % 10_000 \
            if cache_salt else BASE_SEED

    @property
    def http(self) -> Any:
        if self._http is None:
            import httpx

            self._http = httpx.Client(timeout=self.timeout_s)
        return self._http

    def cache_key(self, system: str, messages: list[dict[str, Any]], max_tokens: int,
                  json_schema: dict[str, Any] | None) -> str:
        payload: dict[str, Any] = {
            "backend": "ollama", "model": self.model, "system": system, "messages": messages,
            "max_tokens": max_tokens, "json_schema": json_schema, "effort": self.effort,
            "num_ctx": self.num_ctx, "seed": self.seed,
        }
        if self.cache_salt:
            payload["salt"] = self.cache_salt
        return hashlib.sha1(canonical_json(payload).encode()).hexdigest()

    @staticmethod
    def _text(content: Any) -> str:
        if isinstance(content, str):
            return content
        return "".join(b.get("text", "") for b in content if isinstance(b, dict))

    def build_request(self, system: str, messages: list[dict[str, Any]], max_tokens: int,
                      json_schema: dict[str, Any] | None) -> dict[str, Any]:
        think = self.effort is not None
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}] + [
                {"role": m["role"], "content": self._text(m["content"])} for m in messages],
            "stream": False,
            "think": think,
            "options": {
                "num_ctx": self.num_ctx,
                "num_predict": max_tokens + (THINKING_HEADROOM if think else 0),
                "seed": self.seed,
            },
        }
        if json_schema is not None:
            body["format"] = strict_schema(json_schema)
        return body

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        r = self.http.post(f"{self.host}/api/chat", json=body)
        if r.status_code != 200:
            raise RuntimeError(f"Ollama {r.status_code}: {r.text[:500]}")
        return r.json()

    # ------------------------------------------------------------------ API
    def complete(self, system: str, messages: list[dict[str, Any]], *,
                 max_tokens: int = 4000, json_schema: dict[str, Any] | None = None) -> LLMResponse:
        key = self.cache_key(system, messages, max_tokens, json_schema)
        path = self.cache_dir / f"{key}.json" if self.cache_dir else None
        if path is not None and path.exists():
            stored = LLMResponse.model_validate_json(path.read_text())
            return stored.model_copy(update={"cached": True, "latency_ms": 0})

        body = self.build_request(system, messages, max_tokens, json_schema)
        t0 = time.perf_counter()
        data = self._post(body)
        latency_ms = int((time.perf_counter() - t0) * 1000)
        self.n_api_calls += 1

        prompt_tokens = data.get("prompt_eval_count") or 0
        sent_chars = sum(len(m["content"]) for m in body["messages"]) \
            + len(json.dumps(body.get("format") or {}))
        if prompt_tokens and prompt_tokens < sent_chars / 8:
            # about 3 to 4 characters per token; under 1 token per 8 characters means a cut
            raise ContextTruncated(f"sent ~{sent_chars} chars but Ollama counted {prompt_tokens} "
                                   f"prompt tokens (num_ctx={self.num_ctx})")

        done = data.get("done_reason")
        stop_reason = _STOP.get(done, done)
        text = (data.get("message") or {}).get("content", "") or ""
        result = LLMResponse(
            text=text, input_tokens=prompt_tokens,
            output_tokens=data.get("eval_count") or 0,   # includes thinking tokens
            cache_read_tokens=0, latency_ms=latency_ms, cost_usd=0.0,
            model=self.model, cached=False, stop_reason=stop_reason,
        )
        if path is not None and stop_reason not in ("refusal", "max_tokens"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result.model_dump(mode="json")))
        return result
