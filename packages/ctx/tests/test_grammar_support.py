"""Whether a provider compiles tool grammars, and how the answer is learned.

Three layers are pinned here: a declared ``supports_grammar``, the in-process
memory of an endpoint that refused the field, and the transport's downgrade
that turns the refusal into a working request and a remembered answer.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from ctx.ai import grammar_support
from ctx.ai.base import ProviderConfig
from ctx.ai.provider_catalog import _parse_entry
from ctx.ai.providers.openai_sdk import OpenAISDKProvider
from ctx.ai.sdk.openai import (
    _apply_rejected_params,
    _downgrade_body,
    _tool_param,
    reset_rejected_params,
)
from ctx.protocol.types import ConstrainedSampling, ToolDefinition

GRAMMAR = 'start: "{" "}"'


@pytest.fixture(autouse=True)
def clean_state():
    grammar_support.reset()
    reset_rejected_params()
    yield
    grammar_support.reset()
    reset_rejected_params()


def entry(**extra: object) -> dict:
    return {"slug": "gateway", "family": "openai_compat", **extra}


def test_an_unknown_provider_is_tried():
    assert grammar_support.declared("gateway") is None
    assert grammar_support.supports("gateway", "https://gw", "m") is True


def test_a_declared_answer_is_authoritative():
    assert _parse_entry(entry(supports_grammar=True)).supports_grammar is True
    assert _parse_entry(entry(supports_grammar=False)).supports_grammar is False
    assert _parse_entry(entry()).supports_grammar is None


def test_a_learnt_refusal_is_per_endpoint_and_model():
    grammar_support.note_unsupported("gateway", "https://gw/", "m")
    assert grammar_support.supports("gateway", "https://gw", "m") is False
    assert grammar_support.supports("gateway", "https://gw", "other") is True
    assert grammar_support.supports("gateway", "https://elsewhere", "m") is True
    assert grammar_support.unavailable() == {("gateway", "https://gw", "m")}


def declare(monkeypatch: pytest.MonkeyPatch, answer: bool) -> None:
    from ctx.ai import provider_catalog

    monkeypatch.setattr(
        provider_catalog, "get", lambda slug: SimpleNamespace(supports_grammar=answer)
    )


def test_a_declared_yes_survives_a_learnt_no(monkeypatch: pytest.MonkeyPatch):
    declare(monkeypatch, True)
    grammar_support.note_unsupported("gateway", "https://gw", "m")
    assert grammar_support.supports("gateway", "https://gw", "m") is True


def test_a_declared_no_is_respected(monkeypatch: pytest.MonkeyPatch):
    declare(monkeypatch, False)
    assert grammar_support.supports("gateway", "https://gw", "m") is False


def body_with_grammar() -> dict:
    return {
        "model": "m",
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "apply_patch",
                    "parameters": {"type": "object"},
                    "grammar": {"type": "lark", "definition": GRAMMAR},
                },
            }
        ],
    }


def test_a_400_naming_the_grammar_strips_it_and_is_remembered():
    tried: set[str] = set()
    downgraded = _downgrade_body(
        body_with_grammar(),
        "400: Unrecognized request argument supplied: grammar",
        tried,
        owner=("gateway", "https://gw", "m"),
    )
    assert downgraded is not None
    assert "grammar" not in downgraded["tools"][0]["function"]
    assert tried == {"grammar"}
    assert grammar_support.supports("gateway", "https://gw", "m") is False

    # Later requests are built without it, without another 400.
    assert (
        "grammar" not in _apply_rejected_params(body_with_grammar(), tried)["tools"][0]["function"]
    )


def test_an_unrelated_400_leaves_the_grammar_alone():
    tried: set[str] = set()
    downgraded = _downgrade_body(
        body_with_grammar(), "400: context length exceeded", tried, owner=("gateway", "", "m")
    )
    assert downgraded is None
    assert tried == set()
    assert grammar_support.supports("gateway", "", "m") is True


def provider_with(compiles: bool) -> OpenAISDKProvider:
    provider = object.__new__(OpenAISDKProvider)
    provider.config = ProviderConfig(provider="gateway", model="m", base_url="https://gw")
    provider._sdk = cast(Any, SimpleNamespace(base_url="https://gw"))
    provider._compiles_grammars = lambda: compiles
    return provider


def definition(variants: dict[str, str]) -> ToolDefinition:
    return ToolDefinition(
        name="apply_patch",
        description="edit",
        parameters={"type": "object"},
        constrained_sampling=ConstrainedSampling(variants=variants),
    )


def test_a_compiling_provider_is_sent_the_lark_grammar():
    converted = provider_with(True)._convert_tools([definition({"lark": GRAMMAR})])
    assert converted[0]["function"]["grammar"] == {"type": "lark", "definition": GRAMMAR}


def test_a_provider_that_refused_is_sent_none():
    converted = provider_with(False)._convert_tools([definition({"lark": GRAMMAR})])
    assert "grammar" not in converted[0]["function"]


def test_a_dialect_the_tool_lacks_is_not_sent():
    converted = provider_with(True)._convert_tools([definition({"gbnf": GRAMMAR})])
    assert "grammar" not in converted[0]["function"]


def test_learning_switches_the_next_request():
    provider = provider_with(True)
    provider._compiles_grammars = OpenAISDKProvider._compiles_grammars.__get__(provider)
    sent = provider._convert_tools([definition({"lark": GRAMMAR})])[0]["function"]
    assert "grammar" in sent

    grammar_support.note_unsupported("gateway", "https://gw", "m")
    assert "grammar" not in provider._convert_tools([definition({"lark": GRAMMAR})])[0]["function"]


def test_the_wire_entry_keeps_the_grammar():
    entry = _tool_param(
        {
            "type": "function",
            "function": {
                "name": "apply_patch",
                "parameters": {"type": "object"},
                "grammar": {"type": "lark", "definition": GRAMMAR},
            },
        }
    )
    assert entry["function"]["grammar"] == {"type": "lark", "definition": GRAMMAR}
