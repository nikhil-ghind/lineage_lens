"""Phase 3: LLM client (cache, cost log, budget guard) and backend smoke tests."""

import json
import os

import pytest

from llm import client as llm
from llm.client import BudgetError, LLMClient
from tools.toolbox import tool_specs

MSGS = [{"role": "system", "content": "You investigate failed data pipelines."},
        {"role": "user", "content": "A run failed. What is your first step?"}]


def fake_transport(calls):
    def send(req):
        calls.append(req)
        return {"text": "ok", "tool_calls": [{"name": "get_failed_run", "args": {}}], "input_tokens": 1000,
                "output_tokens": 200, "thinking_tokens": 300, "model_version": "fake", "raw_finish": "STOP"}
    return send


@pytest.fixture
def mk(tmp_path):
    def make(backend="ollama", model="qwen3.5:9b", calls=None, **kw):
        return LLMClient(backend, model, cache_dir=tmp_path / "cache", cost_log=tmp_path / "cost.jsonl",
                         transport=fake_transport(calls if calls is not None else []), **kw)
    return make


def test_cache_hit_makes_zero_model_calls(mk):
    calls = []
    c = mk(calls=calls)
    r1 = c.chat(MSGS, tools=tool_specs())
    r2 = c.chat(MSGS, tools=tool_specs())
    assert len(calls) == 1 and c.n_backend_calls == 1
    assert not r1.cached and r2.cached
    assert r2.tool_calls == r1.tool_calls and r2.request_hash == r1.request_hash


def test_cache_key_covers_the_whole_request(mk):
    calls = []
    c = mk(calls=calls)
    c.chat(MSGS)
    c.chat(MSGS, tools=tool_specs())                      # different tools
    c.chat(MSGS + [{"role": "user", "content": "more"}])  # different messages
    mk(calls=calls, temperature=0.7).chat(MSGS)          # different sampling
    mk(calls=calls, model="qwen3:8b").chat(MSGS)          # different model
    assert len(calls) == 5


def test_every_call_is_cost_logged(mk, tmp_path):
    c = mk()
    c.chat(MSGS)
    c.chat(MSGS)
    lines = [json.loads(l) for l in (tmp_path / "cost.jsonl").read_text().splitlines()]
    assert [l["cached"] for l in lines] == [False, True]
    assert lines[0]["input_tokens"] == 1000 and lines[0]["cost_usd"] == 0.0


def test_paid_call_needs_explicit_approval(mk, monkeypatch):
    monkeypatch.delenv("LL_ALLOW_PAID", raising=False)
    calls = []
    with pytest.raises(BudgetError, match="LL_ALLOW_PAID"):
        mk("gemini", "gemini-3.8-flash", calls=calls).chat(MSGS)
    assert calls == []


def test_paid_call_needs_a_verified_price(mk, monkeypatch):
    monkeypatch.setenv("LL_ALLOW_PAID", "1")
    calls = []
    with pytest.raises(BudgetError, match="no verified price"):
        mk("gemini", "gemini-unpriced-model", calls=calls).chat(MSGS)
    assert calls == []


def test_tier_changes_price_and_cache_key(mk, monkeypatch):
    monkeypatch.setenv("LL_ALLOW_PAID", "1")
    calls = []
    flex = mk("gemini", "gemini-3.8-flash", calls=calls, service_tier="flex").chat(MSGS)
    std = mk("gemini", "gemini-3.8-flash", calls=calls, service_tier="standard").chat(MSGS)
    assert len(calls) == 2 and flex.request_hash != std.request_hash
    assert std.cost_usd == pytest.approx(2 * flex.cost_usd)


def test_cost_and_budget_stop(mk, monkeypatch):
    monkeypatch.setenv("LL_ALLOW_PAID", "1")
    monkeypatch.setattr(llm, "load_prices", lambda: {"gemini:test@standard": {"input_per_m": 1.0, "output_per_m": 10.0}})
    calls = []
    c = mk("gemini", "test", calls=calls, budget_usd=0.01)
    r = c.chat(MSGS)
    # 1000 input at $1/M + (200 output + 300 thinking) at $10/M
    assert r.cost_usd == pytest.approx(0.001 + 0.005)
    c.chat(MSGS + [{"role": "user", "content": "2"}])
    assert c.spent_usd() == pytest.approx(0.012)
    with pytest.raises(BudgetError, match="budget reached"):
        c.chat(MSGS + [{"role": "user", "content": "3"}])
    assert len(calls) == 2


def test_cache_hit_spends_nothing_but_keeps_its_standalone_cost(mk, monkeypatch):
    monkeypatch.setenv("LL_ALLOW_PAID", "1")
    monkeypatch.setattr(llm, "load_prices", lambda: {"gemini:test@standard": {"input_per_m": 1.0, "output_per_m": 10.0}})
    c = mk("gemini", "test")
    first, again = c.chat(MSGS), c.chat(MSGS)
    assert not first.cached and again.cached
    assert again.cost_usd == 0.0 and again.standalone_cost_usd == pytest.approx(first.cost_usd) == pytest.approx(0.006)
    assert c.spent_usd() == pytest.approx(0.006)  # the budget only counts real spend


def test_paid_prices_carry_a_verification_date_and_source():
    data = json.loads(llm.PRICES_PATH.read_text())
    paid = {k: v for k, v in data["models"].items() if k.split(":")[0] in llm.PAID_BACKENDS}
    if any(v["input_per_m"] is not None for v in paid.values()):
        assert data["verified_on"] and data["source"].startswith("https://")


# ---------------------------------------------------------------- real backends

def _ollama_up():
    try:
        import ollama
        return any(m.model.startswith("qwen3.5:9b") for m in ollama.Client().list().models)
    except Exception:
        return False


@pytest.mark.skipif(not _ollama_up(), reason="Ollama with qwen3.5:9b not running")
def test_qwen_smoke_tool_call(tmp_path):
    c = LLMClient("ollama", "qwen3.5:9b", thinking="off", cache_dir=tmp_path / "c", cost_log=tmp_path / "cost.jsonl")
    r = c.chat([{"role": "system", "content": "You investigate failed data pipelines. Respond with exactly one tool call."},
                {"role": "user", "content": "The run that refreshes fct_daily_revenue failed. Start investigating."}],
               tools=tool_specs())
    assert r.tool_calls, r.text
    assert r.tool_calls[0]["name"] in {s["name"] for s in tool_specs()}
    assert r.input_tokens and r.output_tokens


@pytest.mark.skipif(os.environ.get("LL_GEMINI_SMOKE") != "1", reason="set LL_GEMINI_SMOKE=1 (and LL_ALLOW_PAID=1) once billing is on")
def test_gemini_smoke_tool_call(tmp_path):
    tier = os.environ.get("LL_GEMINI_TIER", "standard")
    c = LLMClient("gemini", "gemini-3.8-flash", service_tier=tier, timeout_s=300,
                  cache_dir=tmp_path / "c", cost_log=llm.DEFAULT_COST_LOG)
    r = c.chat([{"role": "user", "content": "The run that refreshes fct_daily_revenue failed. Call one tool to start."}],
               tools=tool_specs())
    assert r.tool_calls


@pytest.mark.slow
def test_ollama_sees_the_whole_long_prompt(tmp_path):
    """Regression: Ollama's default context silently kept only the tail of long prompts."""
    c = LLMClient("ollama", "qwen3.5:9b", thinking=None, cache_dir=tmp_path / "c", cost_log=tmp_path / "l.jsonl",
                  timeout_s=300, max_output_tokens=20)
    filler = " ".join(f"row{i} value {i * 7}" for i in range(1500))  # well past 4k tokens
    r = c.chat([{"role": "user", "content": "The secret code is PURPLE-42.\n" + filler +
                 "\nWhat is the secret code? Answer with the code only."}])
    assert "PURPLE-42" in r.text and r.input_tokens > 10000
