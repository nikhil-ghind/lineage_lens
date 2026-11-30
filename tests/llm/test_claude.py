"""ClaudeClient against a fake SDK client (never calls the API)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from lineage_lens.llm.claude import ClaudeClient, strict_schema
from lineage_lens.schemas import PlannerTurn


class FakeMessages:
    def __init__(self):
        self.requests: list[dict] = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text='{"ok": true}')],
            stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=1000, output_tokens=200,
                                  cache_read_input_tokens=5000, cache_creation_input_tokens=0),
        )


@pytest.mark.parametrize("model,effort", [
    ("claude-haiku-5-5", "medium"), ("claude-sonnet-5-5", "medium"), ("claude-haiku-4-5", None),
])
def test_request_shape_and_cache(tmp_path, model, effort):
    fake = SimpleNamespace(messages=FakeMessages())
    client = ClaudeClient(model, cache_dir=tmp_path, client=fake)
    schema = PlannerTurn.model_json_schema()
    msgs = [{"role": "user", "content": "alert"}]

    r1 = client.complete("system prompt", msgs, max_tokens=500, json_schema=schema)
    req = fake.messages.requests[0]
    assert not {"temperature", "top_p", "top_k", "thinking"} & set(req)
    assert req["model"] == model and req["max_tokens"] == 500
    assert req["system"][0]["cache_control"] == {"type": "ephemeral"}
    fmt = req["output_config"]["format"]
    assert fmt["type"] == "json_schema" and fmt["schema"]["additionalProperties"] is False
    assert req["output_config"].get("effort") == effort
    assert r1.text == '{"ok": true}' and not r1.cached
    assert r1.cache_read_tokens == 5000 and r1.cost_usd > 0

    r2 = client.complete("system prompt", msgs, max_tokens=500, json_schema=schema)
    assert r2.cached and r2.text == r1.text
    assert len(fake.messages.requests) == 1


def test_strict_schema_adds_additional_properties():
    s = strict_schema(PlannerTurn.model_json_schema())
    assert s["additionalProperties"] is False
    diag = s["$defs"]["Diagnosis"]
    assert diag["additionalProperties"] is False
    assert "minimum" not in diag["properties"]["confidence"]


def test_unknown_model_rejected():
    with pytest.raises(ValueError):
        ClaudeClient("claude-haiku-4-5-20251001")


def test_repeat_salt_gives_separate_cache_entries(tmp_path):
    from lineage_lens.llm.claude import ClaudeClient

    a = ClaudeClient("claude-haiku-5-5", cache_dir=tmp_path)
    b = ClaudeClient("claude-haiku-5-5", cache_dir=tmp_path, cache_salt="r1")
    args = ("sys", [{"role": "user", "content": "hi"}], 100, None)
    assert a.cache_key(*args) != b.cache_key(*args)
    assert a.cache_key(*args) == ClaudeClient("claude-haiku-5-5", cache_dir=tmp_path).cache_key(*args)
