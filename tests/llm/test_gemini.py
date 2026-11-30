"""GeminiClient against a fake HTTP client (never calls the API)."""

from __future__ import annotations

import json

import pytest

from lineage_lens.llm.gemini import GeminiClient
from lineage_lens.schemas import Diagnosis


class FakeResp:
    def __init__(self, status: int, body: dict):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self) -> dict:
        return self._body


class FakeHttp:
    def __init__(self, responses: list[FakeResp]):
        self.responses, self.calls = list(responses), []

    def post(self, url, json=None, headers=None):
        self.calls.append({"url": url, "json": json, "headers": headers})
        return self.responses.pop(0)


def ok(text: str, finish: str = "STOP") -> FakeResp:
    return FakeResp(200, {
        "candidates": [{"finishReason": finish, "content": {"parts": [
            {"text": "thinking...", "thought": True}, {"text": text}]}}],
        "usageMetadata": {"promptTokenCount": 1000, "cachedContentTokenCount": 400,
                          "candidatesTokenCount": 50, "thoughtsTokenCount": 150},
    })


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")


def test_request_shape_usage_and_cache(tmp_path):
    http = FakeHttp([ok('{"a": 1}')])
    c = GeminiClient("gemini-3.8-flash", cache_dir=tmp_path, http=http)
    msgs = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "x"},
            {"role": "user", "content": "go"}]
    r = c.complete("sys", msgs, max_tokens=100, json_schema=Diagnosis.model_json_schema())
    body = http.calls[0]["json"]
    assert http.calls[0]["url"].endswith("/gemini-3.8-flash:generateContent")
    assert http.calls[0]["headers"]["x-goog-api-key"] == "test-key"
    assert [m["role"] for m in body["contents"]] == ["user", "model", "user"]
    gen = body["generationConfig"]
    assert gen["responseMimeType"] == "application/json" and "temperature" not in gen
    assert gen["thinkingConfig"] == {"thinkingLevel": "medium"}
    assert r.text == '{"a": 1}' and r.stop_reason == "end_turn"   # thought parts dropped
    assert (r.input_tokens, r.cache_read_tokens, r.output_tokens) == (600, 400, 200)
    assert r.cost_usd == pytest.approx((600 * 0.75 + 400 * 0.075 + 200 * 3.75) / 1e6)
    again = c.complete("sys", msgs, max_tokens=100, json_schema=Diagnosis.model_json_schema())
    assert again.cached and len(http.calls) == 1


def test_retry_then_truncation_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr("lineage_lens.llm.gemini.time.sleep", lambda s: None)
    http = FakeHttp([FakeResp(429, {"error": "rate"}), ok("{", "MAX_TOKENS")])
    c = GeminiClient("gemini-3.8-flash", cache_dir=tmp_path, http=http)
    r = c.complete("s", [{"role": "user", "content": "u"}])
    assert r.stop_reason == "max_tokens" and len(http.calls) == 2
    assert not list(tmp_path.iterdir())


def test_unknown_model_rejected():
    with pytest.raises(ValueError):
        GeminiClient("gemini-9-ultra")
