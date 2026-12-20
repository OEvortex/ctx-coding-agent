"""Responses payload: optional fields are sent only when configured."""

import json

from ctx.ai.sdk.base import GenerationConfig, Message
from ctx.ai.sdk.openai_responses import OpenAIResponsesSDK


def _sdk() -> OpenAIResponsesSDK:
    return OpenAIResponsesSDK(api_key="k", base_url="https://example.test/v1", provider_slug="gw")


def _cfg(**kwargs) -> GenerationConfig:
    return GenerationConfig(model="m", **kwargs)


def test_minimal_payload_is_model_input_stream_store():
    body = _sdk()._build_payload([Message(role="user", content="hi")], _cfg())
    assert body["model"] == "m"
    assert body["stream"] is True
    assert body["store"] is False
    assert body["input"] == [{"role": "user", "content": "hi"}]
    for absent in ("text", "prompt_cache_key", "parallel_tool_calls", "service_tier", "reasoning"):
        assert absent not in body


def test_response_schema_becomes_text_format():
    schema = {
        "title": "Answer",
        "type": "object",
        "properties": {"a": {"type": "integer"}},
        "required": ["a"],
    }
    body = _sdk()._build_payload(
        [Message(role="user", content="hi")], _cfg(response_schema=schema)
    )
    assert body["text"] == {"format": {"type": "json_schema", "name": "Answer", "schema": schema}}


def test_cache_parallel_and_service_tier_are_forwarded():
    body = _sdk()._build_payload(
        [Message(role="user", content="hi")],
        _cfg(prompt_cache_key="sess-1", parallel_tool_calls=False, service_tier="priority"),
    )
    assert body["prompt_cache_key"] == "sess-1"
    assert body["parallel_tool_calls"] is False
    assert body["service_tier"] == "priority"


def test_reasoning_items_replay_into_input():
    item = json.dumps({"type": "reasoning", "id": "rs_1", "encrypted_content": "enc"})
    messages = [
        Message(role="assistant", content="", metadata={"reasoning_items": [item]}),
        Message(role="user", content="next"),
    ]
    body = _sdk()._build_payload(messages, _cfg())
    assert body["input"][0] == {"type": "reasoning", "id": "rs_1", "encrypted_content": "enc"}


def test_blocking_path_keeps_reasoning_items_for_replay(monkeypatch):
    import pytest
    from ctx.ai.sdk import openai_responses as mod

    data = {
        "model": "m",
        "output": [
            {
                "type": "reasoning",
                "id": "rs_9",
                "encrypted_content": "enc9",
                "summary": [{"type": "summary_text", "text": "thought"}],
            },
            {"type": "message", "content": [{"type": "output_text", "text": "answer"}]},
        ],
        "usage": {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5},
    }

    async def fake_retry(_fn):
        return data

    monkeypatch.setattr(mod, "_retry_on_transient", fake_retry)

    async def run():
        return await _sdk()._generate_blocking([Message(role="user", content="hi")], _cfg(), None)

    result = pytest.importorskip("asyncio").run(run())
    assert result.content == "answer"
    assert result.reasoning_content == "thought"
    assert result.reasoning_items == [json.dumps(data["output"][0])]
