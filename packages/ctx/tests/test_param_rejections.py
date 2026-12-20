"""Rejected optional params are remembered per endpoint, not re-probed."""

from contextlib import AsyncExitStack, asynccontextmanager

import pytest
from ctx.ai.sdk import openai as oai


@pytest.fixture(autouse=True)
def _clean_cache():
    oai.reset_rejected_params()
    yield
    oai.reset_rejected_params()


def test_sampling_knobs_are_not_sent_on_chat_completions():
    from ctx.ai.sdk.base import GenerationConfig, Message

    sdk = oai.OpenAISDK(api_key="k", base_url="https://example.test/v1", provider_slug="strict")
    cfg = GenerationConfig(model="m", top_p=0.9, frequency_penalty=0.5, presence_penalty=0.3)
    body = sdk._build_kwargs([Message(role="user", content="hi")], cfg)
    assert "top_p" not in body
    assert "frequency_penalty" not in body
    assert "presence_penalty" not in body


def test_a_rejected_rename_is_preapplied():
    out = oai._apply_rejected_params(
        {"max_completion_tokens": 5}, {"max_completion_tokens"}, oai._PARAM_FALLBACKS
    )
    assert "max_completion_tokens" not in out
    assert out["max_tokens"] == 5


def test_when_both_spellings_were_rejected_neither_is_sent():
    out = oai._apply_rejected_params(
        {"max_completion_tokens": 5}, {"max_completion_tokens", "max_tokens"}, oai._PARAM_FALLBACKS
    )
    assert "max_completion_tokens" not in out
    assert "max_tokens" not in out


def test_a_rejected_tool_schema_is_pre_flattened():
    tools = [{"function": {"name": "t", "parameters": {"oneOf": [{"type": "string"}]}}}]
    out = oai._apply_rejected_params({"tools": tools}, {"tools"}, oai._PARAM_FALLBACKS)
    assert "oneOf" not in str(out["tools"])
    assert "anyOf" in str(out["tools"])


def test_the_cache_is_per_endpoint_and_model():
    class FakeSDK:
        base_url = "https://example.test/v1"
        _provider_slug = "strict"

    first = oai._rejected_params(FakeSDK(), "model-a", "chat")
    first.add("stream_options")
    assert "stream_options" not in oai._rejected_params(FakeSDK(), "model-b", "chat")
    assert "stream_options" not in oai._rejected_params(FakeSDK(), "model-a", "responses")
    assert "stream_options" in oai._rejected_params(FakeSDK(), "model-a", "chat")


@pytest.mark.asyncio
async def test_a_rejected_param_is_probed_once_across_calls(monkeypatch):
    bodies: list[dict] = []

    @asynccontextmanager
    async def fake_post(self, url, body, headers):
        bodies.append(dict(body))
        if "stream_options" in body:
            raise RuntimeError(
                "OpenAI API error 400: Unrecognized request argument supplied: stream_options"
            )
        yield object()

    monkeypatch.setattr(oai.OpenAISDK, "_post_stream", fake_post)
    sdk = oai.OpenAISDK(api_key="k", base_url="https://example.test/v1", provider_slug="strict")
    body = {"model": "m", "stream": True, "stream_options": {"include_usage": True}}

    for _ in range(3):
        stack = AsyncExitStack()
        await sdk._open_stream(stack, "https://example.test/v1/chat/completions", body, {})
        await stack.aclose()

    # One 400 on the first call, then three straight successes.
    assert len(bodies) == 4
    assert all("stream_options" not in sent for sent in bodies[1:])
