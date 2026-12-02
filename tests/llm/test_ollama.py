"""OllamaClient against a fake HTTP client (never calls a real server)."""

from __future__ import annotations

import json

import pytest

from lineage_lens.llm.ollama import THINKING_HEADROOM, ContextTruncated, OllamaClient
from lineage_lens.schemas import Diagnosis


class FakeResp:
    def __init__(self, status: int, body: dict):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self) -> dict:
        return self._body


class FakeHttp:
    def __init__(self, responses: list[FakeResp]):
        self.responses, self.calls = list(responses), []

    def post(self, url, json=None):
        self.calls.append({"url": url, "json": json})
        return self.responses.pop(0)


def ok(text: str, done: str = "stop", prompt_tokens: int = 1000) -> FakeResp:
    return FakeResp(200, {
        "message": {"role": "assistant", "content": text, "thinking": "hmm..."},
        "done": True, "done_reason": done,
        "prompt_eval_count": prompt_tokens, "eval_count": 200,
    })


MSGS = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "x"},
        {"role": "user", "content": "go"}]


def test_request_shape_usage_and_cache(tmp_path):
    http = FakeHttp([ok('{"a": 1}', prompt_tokens=900)])
    c = OllamaClient("qwen3.5:9b", cache_dir=tmp_path, http=http, host="http://h:1")
    r = c.complete("sys", MSGS, max_tokens=100, json_schema=Diagnosis.model_json_schema())
    body = http.calls[0]["json"]
    assert http.calls[0]["url"] == "http://h:1/api/chat"
    assert [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "user"]
    assert body["messages"][0]["content"] == "sys" and body["stream"] is False
    assert body["think"] is True
    opts = body["options"]
    assert opts["num_ctx"] == 32768 and opts["num_predict"] == 100 + THINKING_HEADROOM
    assert "temperature" not in opts and isinstance(opts["seed"], int)
    assert body["format"]["additionalProperties"] is False   # same strict schema as Claude
    assert r.text == '{"a": 1}' and r.stop_reason == "end_turn"   # thinking not in text
    assert (r.input_tokens, r.output_tokens, r.cost_usd) == (900, 200, 0.0)
    again = c.complete("sys", MSGS, max_tokens=100, json_schema=Diagnosis.model_json_schema())
    assert again.cached and len(http.calls) == 1


def test_thinking_off_when_no_effort(tmp_path):
    http = FakeHttp([ok("plain")])
    c = OllamaClient("qwen3.5:9b", effort=None, cache_dir=tmp_path, http=http)
    c.complete("s", [{"role": "user", "content": "u"}], max_tokens=50)
    body = http.calls[0]["json"]
    assert body["think"] is False and body["options"]["num_predict"] == 50
    assert "format" not in body


def test_length_stop_not_cached(tmp_path):
    http = FakeHttp([ok("{", done="length", prompt_tokens=5)])
    c = OllamaClient("qwen3.5:9b", cache_dir=tmp_path, http=http)
    r = c.complete("s", [{"role": "user", "content": "u"}])
    assert r.stop_reason == "max_tokens"
    assert not list(tmp_path.iterdir())


def test_truncated_prompt_raises(tmp_path):
    http = FakeHttp([ok("{}", prompt_tokens=10)])
    c = OllamaClient("qwen3.5:9b", cache_dir=tmp_path, http=http)
    with pytest.raises(ContextTruncated):
        c.complete("s" * 4000, [{"role": "user", "content": "u" * 4000}])


def test_repeat_salt_changes_seed_and_cache_key(tmp_path):
    a = OllamaClient("qwen3.5:9b", cache_dir=tmp_path, http=FakeHttp([]))
    b = OllamaClient("qwen3.5:9b", cache_dir=tmp_path, http=FakeHttp([]), cache_salt="r1")
    assert a.seed != b.seed
    assert a.cache_key("s", MSGS, 10, None) != b.cache_key("s", MSGS, 10, None)


def test_server_error_raises(tmp_path):
    c = OllamaClient("qwen3.5:9b", cache_dir=tmp_path, http=FakeHttp([FakeResp(500, {"e": 1})]))
    with pytest.raises(RuntimeError, match="Ollama 500"):
        c.complete("s", [{"role": "user", "content": "u"}])
