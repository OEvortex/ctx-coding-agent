from __future__ import annotations

from ctx.agent.turn import _TurnRunner
from ctx.ai.base import BaseProvider, ProviderConfig
from ctx.ai.tool_parser import extract_text_and_tool_calls, has_text_tool_calls
from ctx.core.events import TextEndEvent, ToolStartEvent
from ctx.protocol.types import TextContent


class _FakeProvider(BaseProvider):
    name = "fake"

    def __init__(self) -> None:
        super().__init__(ProviderConfig(provider="fake", model="m", base_url="http://x"))

    async def _stream_impl(self, *args, **kwargs): ...

    def should_retry_for_error(self, error: Exception) -> bool:
        return False


def _runner() -> _TurnRunner:
    return _TurnRunner(
        provider=_FakeProvider(),
        messages=[],
        tools=[],
        system_prompt=None,
        turn=0,
        cancel_event=None,
        retry_delays=[0],
    )


def test_extracts_dsml_invocation_and_converts_parameter_values() -> None:
    content = (
        'Before\n<|DSML|invoke name="search">'
        '<|DSML|parameter name="query" string="true">cats</|DSML|parameter>'
        '<|DSML|parameter name="limit">3</|DSML|parameter>'
        '<|DSML|parameter name="filters">["recent", "images"]</|DSML|parameter>'
        "</|DSML|invoke>\nAfter"
    )

    assert has_text_tool_calls(content)
    cleaned, calls = extract_text_and_tool_calls(content)

    assert cleaned == "Before\n\nAfter"
    assert calls == [
        {
            "name": "search",
            "arguments": {"query": "cats", "limit": 3, "filters": ["recent", "images"]},
        }
    ]


def test_extracts_fullwidth_dsml_and_keeps_mixed_call_order() -> None:
    content = (
        '<function=first value="1"/> '
        '<\uff5cDSML\uff5cinvoke name="second">'
        '<\uff5cDSML\uff5cparameter name="text" string="true">hello</\uff5cDSML\uff5cparameter>'
        "</\uff5cDSML\uff5cinvoke>"
    )

    _, calls = extract_text_and_tool_calls(content)

    assert calls == [
        {"name": "first", "arguments": {"value": "1"}},
        {"name": "second", "arguments": {"text": "hello"}},
    ]


def test_incomplete_dsml_is_not_converted_or_removed() -> None:
    content = '<\uff5cDSML\uff5cinvoke name="search"><\uff5cDSML\uff5cparameter name="query">cats'

    assert has_text_tool_calls(content)
    assert extract_text_and_tool_calls(content) == (content, [])


def test_dsml_call_is_queued_as_a_normal_tool_call_at_text_finalization() -> None:
    runner = _runner()
    content = (
        'Checking now. <\uff5cDSML\uff5cinvoke name="search">'
        '<\uff5cDSML\uff5cparameter name="query" string="true">weather</\uff5cDSML\uff5cparameter>'
        "</\uff5cDSML\uff5cinvoke>"
    )

    runner._on_text_part(content)
    events = runner._finalize_current_state()

    assert any(isinstance(event, TextEndEvent) for event in events)
    assert any(isinstance(event, ToolStartEvent) for event in events)
    first = runner._content[0]
    assert isinstance(first, TextContent) and first.text == "Checking now."
    assert runner._pending_tool_calls[0]["name"] == "search"
    assert runner._pending_tool_calls[0]["initial_arguments"] == {"query": "weather"}
    assert runner._tool_call_count == 1
