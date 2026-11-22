"""One interface for both backbones: Gemini (hosted) and Qwen via Ollama (local).

  client = LLMClient("ollama", "qwen3.5:9b")
  resp = client.chat([{"role": "system", "content": ...}, {"role": "user", "content": ...}], tools=tool_specs())

Every call:
  - is cached on disk by a hash of the full request (same request -> no model call),
  - is appended to a cost log (tokens, latency, cost, cache hit),
  - for paid backends, must pass the budget guard: LL_ALLOW_PAID=1 must be set,
    the model's price must be verified in prices.json, and spend so far must be
    under the limit (default $25, below the $30 account cap).

Messages use one neutral format:
  {"role": "system" | "user" | "assistant" | "tool", "content": str,
   "tool_calls": [{"name": str, "args": dict}]   (assistant only, optional)
   "name": str                                   (tool only: which tool answered)}
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from tools.ledger import canonical, sha256

REPO = Path(__file__).resolve().parent.parent
PRICES_PATH = Path(__file__).resolve().parent / "prices.json"
DEFAULT_CACHE = REPO / "runs" / "llm_cache"
DEFAULT_COST_LOG = REPO / "runs" / "llm_costs.jsonl"
PAID_BACKENDS = {"gemini"}


class BudgetError(RuntimeError):
    pass


class ContextTruncated(RuntimeError):
    """The backend reported far fewer prompt tokens than were sent: it silently dropped part of the prompt."""


# Ollama's default context window silently keeps only the tail of a longer prompt (found 2026-11-20:
# a 27k-token prompt was cut to 2,050 tokens). Every Ollama request sets it explicitly.
OLLAMA_NUM_CTX = 16384


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[dict]
    input_tokens: int | None
    output_tokens: int | None
    thinking_tokens: int | None
    model_version: str | None
    latency_s: float
    cached: bool = False
    cost_usd: float | None = None  # money actually spent on this call (0 on a cache hit)
    # what the call costs when run standalone (priced from its tokens even on a cache hit), so configs
    # that share cached calls are still compared at their true per-run cost
    standalone_cost_usd: float | None = None
    request_hash: str = ""
    raw_finish: str | None = None
    extra: dict = field(default_factory=dict)


def load_api_key(name: str = "GEMINI_API_KEY") -> str | None:
    """Environment first, then repo .env, then the .env one level above the repo (kept outside git)."""
    if os.environ.get(name):
        return os.environ[name].strip().strip('"').strip("'")
    from dotenv import dotenv_values
    for p in (REPO / ".env", REPO.parent / ".env"):
        if p.exists():
            v = dotenv_values(p).get(name)
            if v:
                return v.strip().strip('"').strip("'")
    return None


def load_prices() -> dict:
    return json.loads(PRICES_PATH.read_text())["models"]


class LLMClient:
    def __init__(
        self,
        backend: str,
        model: str,
        *,
        temperature: float = 0.0,
        seed: int = 0,
        max_output_tokens: int = 2048,
        thinking: str | None = "low",  # gemini: thinking_level; ollama: None/"off" disables thinking
        cache_dir: Path = DEFAULT_CACHE,
        cost_log: Path = DEFAULT_COST_LOG,
        budget_usd: float = 25.0,
        timeout_s: float = 120.0,
        service_tier: str = "standard",  # gemini only: "standard" (default) or "flex" (half price, best effort; 503s and timeouts seen 2026-11-20)
        transport=None,  # tests inject a fake: transport(request) -> dict
        num_ctx: int = OLLAMA_NUM_CTX,  # ollama only: context window (prompt + reply)
    ):
        if backend not in ("ollama", "gemini"):
            raise ValueError(backend)
        self.backend, self.model = backend, model
        self.temperature, self.seed, self.max_output_tokens, self.thinking = temperature, seed, max_output_tokens, thinking
        self.cache_dir, self.cost_log = Path(cache_dir), Path(cost_log)
        self.budget_usd, self.timeout_s = budget_usd, timeout_s
        if service_tier not in ("flex", "standard"):
            raise ValueError(service_tier)
        self.service_tier = service_tier if backend == "gemini" else None
        self.num_ctx = num_ctx if backend == "ollama" else None
        self._transport = transport
        self.n_backend_calls = 0

    # ---------------------------------------------------------- public
    def chat(self, messages: list[dict], tools: list[dict] | None = None, use_cache: bool = True,
             json_schema: dict | None = None) -> LLMResponse:
        """json_schema constrains the reply to JSON matching the schema (structured output)."""
        request = {
            "backend": self.backend, "model": self.model, "messages": messages, "tools": tools or [],
            "json_schema": json_schema,
            "temperature": self.temperature, "seed": self.seed,
            "max_output_tokens": self.max_output_tokens, "thinking": self.thinking,
            "service_tier": self.service_tier,
        }
        if self.backend == "ollama":
            request["num_ctx"] = self.num_ctx  # part of the cache key: old truncated replies are never reused
        key = sha256(request)
        path = self.cache_dir / f"{key}.json"
        if use_cache and path.exists():
            resp = LLMResponse(**json.loads(path.read_text()))
            resp.cached, resp.cost_usd = True, 0.0
            resp.standalone_cost_usd = self._cost(resp, self._price())
            self._log(resp)
            return resp

        price = self._check_budget()
        t0 = time.perf_counter()
        out = (self._transport or self._send)(request)
        self.n_backend_calls += 1
        resp = LLMResponse(latency_s=round(time.perf_counter() - t0, 3), request_hash=key, **out)
        resp.cost_usd = self._cost(resp, price)
        resp.standalone_cost_usd = resp.cost_usd
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(resp), indent=1, default=str))
        self._log(resp)
        return resp

    def spent_usd(self) -> float:
        if not self.cost_log.exists():
            return 0.0
        total = 0.0
        for line in self.cost_log.read_text().splitlines():
            e = json.loads(line)
            if e["backend"] == self.backend and e.get("cost_usd"):
                total += e["cost_usd"]
        return total

    # ---------------------------------------------------------- budget and cost
    def _price(self) -> dict | None:
        key = f"{self.backend}:{self.model}" + (f"@{self.service_tier}" if self.service_tier else "")
        return load_prices().get(key)

    def _check_budget(self) -> dict | None:
        price = self._price()
        if self.backend not in PAID_BACKENDS:
            return price
        if os.environ.get("LL_ALLOW_PAID") != "1":
            raise BudgetError("paid model call blocked: set LL_ALLOW_PAID=1 only after the run is approved")
        if not price or price.get("input_per_m") is None or price.get("output_per_m") is None:
            raise BudgetError(f"no verified price for {self.backend}:{self.model}@{self.service_tier} in llm/prices.json")
        spent = self.spent_usd()
        if spent >= self.budget_usd:
            raise BudgetError(f"budget reached: spent ${spent:.4f} of ${self.budget_usd:.2f}")
        return price

    @staticmethod
    def _cost(resp: LLMResponse, price: dict | None) -> float | None:
        if not price or price.get("input_per_m") is None:
            return None
        out = (resp.output_tokens or 0) + (resp.thinking_tokens or 0)  # thinking billed as output
        return round(((resp.input_tokens or 0) * price["input_per_m"] + out * price["output_per_m"]) / 1e6, 8)

    def _log(self, resp: LLMResponse) -> None:
        self.cost_log.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(), "backend": self.backend, "model": self.model,
            "service_tier": self.service_tier,
            "request_hash": resp.request_hash, "cached": resp.cached, "input_tokens": resp.input_tokens,
            "output_tokens": resp.output_tokens, "thinking_tokens": resp.thinking_tokens,
            "latency_s": resp.latency_s, "cost_usd": resp.cost_usd,
        }
        with self.cost_log.open("a") as f:
            f.write(canonical(entry) + "\n")

    # ---------------------------------------------------------- transports
    def _send(self, req: dict) -> dict:
        return self._send_ollama(req) if self.backend == "ollama" else self._send_gemini(req)

    def _send_ollama(self, req: dict) -> dict:
        import ollama
        client = ollama.Client(host=os.environ.get("OLLAMA_HOST", "http://localhost:11434"), timeout=self.timeout_s)
        messages = []
        for m in req["messages"]:
            msg = {"role": m["role"], "content": m.get("content", "")}
            if m.get("tool_calls"):
                msg["tool_calls"] = [{"function": {"name": c["name"], "arguments": c["args"]}} for c in m["tool_calls"]]
            if m["role"] == "tool" and m.get("name"):
                msg["tool_name"] = m["name"]
            messages.append(msg)
        tools = [{"type": "function", "function": t} for t in req["tools"]] or None
        think = req["thinking"] not in (None, "off")
        r = client.chat(
            model=req["model"], messages=messages, tools=tools, think=think, format=req.get("json_schema"),
            options={"temperature": req["temperature"], "seed": req["seed"], "num_predict": req["max_output_tokens"],
                     "num_ctx": req["num_ctx"]},
        )
        sent_chars = sum(len(m["content"] or "") for m in messages) + len(json.dumps(req.get("json_schema") or {}))
        if r.prompt_eval_count is not None and r.prompt_eval_count < sent_chars / 8:
            # about 3 to 4 characters per token; under 1 token per 8 characters means the prompt was cut
            raise ContextTruncated(f"sent ~{sent_chars} chars but the backend counted {r.prompt_eval_count} prompt "
                                   f"tokens (num_ctx={req['num_ctx']})")
        calls = [{"name": c.function.name, "args": dict(c.function.arguments or {})} for c in (r.message.tool_calls or [])]
        return {
            "text": r.message.content or "", "tool_calls": calls,
            "input_tokens": r.prompt_eval_count, "output_tokens": r.eval_count,
            "thinking_tokens": None,  # Ollama counts thinking inside eval_count
            "model_version": req["model"], "raw_finish": r.done_reason,
        }

    def _send_gemini(self, req: dict) -> dict:
        from google import genai
        from google.genai import types

        key = load_api_key()
        if not key:
            raise BudgetError("GEMINI_API_KEY not found")
        client = genai.Client(api_key=key, http_options=types.HttpOptions(
            timeout=int(self.timeout_s * 1000), retry_options=types.HttpRetryOptions(attempts=2)))
        system = "\n\n".join(m["content"] for m in req["messages"] if m["role"] == "system") or None
        contents = []
        for m in req["messages"]:
            if m["role"] == "user":
                contents.append(types.Content(role="user", parts=[types.Part(text=m["content"])]))
            elif m["role"] == "assistant":
                parts = [types.Part(text=m["content"])] if m.get("content") else []
                parts += [types.Part(function_call=types.FunctionCall(name=c["name"], args=c["args"])) for c in m.get("tool_calls", [])]
                contents.append(types.Content(role="model", parts=parts))
            elif m["role"] == "tool":
                contents.append(types.Content(role="user", parts=[types.Part(function_response=types.FunctionResponse(
                    name=m["name"], response={"result": m["content"]}))]))
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=req["temperature"], seed=req["seed"], max_output_tokens=req["max_output_tokens"],
            service_tier=types.ServiceTier(req["service_tier"]),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            tools=[types.Tool(function_declarations=[
                types.FunctionDeclaration(name=t["name"], description=t["description"], parameters_json_schema=t["parameters"])
                for t in req["tools"]])] if req["tools"] else None,
            thinking_config=types.ThinkingConfig(thinking_level=req["thinking"].upper()) if req["thinking"] else None,
            response_mime_type="application/json" if req.get("json_schema") else None,
            response_json_schema=req.get("json_schema"),
        )
        r = client.models.generate_content(model=req["model"], contents=contents, config=config)
        parts = (r.candidates[0].content.parts or []) if r.candidates and r.candidates[0].content else []
        u = r.usage_metadata
        return {
            "text": "".join(p.text for p in parts if p.text and not getattr(p, "thought", False)),
            "tool_calls": [{"name": p.function_call.name, "args": dict(p.function_call.args or {})} for p in parts if p.function_call],
            "input_tokens": u.prompt_token_count if u else None,
            "output_tokens": u.candidates_token_count if u else None,
            "thinking_tokens": u.thoughts_token_count if u else None,
            "model_version": r.model_version,
            "raw_finish": str(r.candidates[0].finish_reason) if r.candidates else None,
        }
