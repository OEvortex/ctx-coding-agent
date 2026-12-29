"""Tests for the ``mini-harness`` example plugin."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from ctx.core.events import (
    AgentEndEvent,
    AgentStartEvent,
    TextDeltaEvent,
    TextEndEvent,
    TurnEndEvent,
)
from ctx.plugins.services import ToolService
from ctx.plugins.testkit import test_plugin
from ctx.protocol.types import StopReason, StreamDone, TextPart, UserMessage

EXAMPLE = Path(__file__).resolve().parents[1]


class _Stream:
    def __init__(self, parts: list[Any]) -> None:
        self._parts = list(parts)

    def __aiter__(self) -> _Stream:
        return self

    async def __anext__(self) -> Any:
        if not self._parts:
            raise StopAsyncIteration
        return self._parts.pop(0)

    async def aclose(self) -> None:
        pass


class _Provider:
    def __init__(self, parts: list[Any]) -> None:
        self.parts = parts
        self.requests: list[dict[str, Any]] = []

    async def stream(self, messages: list[Any], **kwargs: Any) -> _Stream:
        self.requests.append({"messages": list(messages), **kwargs})
        return _Stream(self.parts)


class _Session:
    def __init__(self) -> None:
        self.messages: list[Any] = []

    def append_message(self, message: Any) -> None:
        self.messages.append(message)


def _load(**kwargs: Any):
    return test_plugin(EXAMPLE, services={"tools": ToolService()}, **kwargs)


async def _collect(iterator: Any) -> list[Any]:
    return [event async for event in iterator]


def test_provides_the_agent_loop_service():
    result = _load()
    try:
        assert result.failures == []
        assert type(result.ctx["agentLoop"]).__name__ == "MiniAgentLoop"
    finally:
        result.close()


def test_runs_a_turn_and_streams_text_as_events():
    result = _load()
    try:
        loop = result.ctx["agentLoop"]
        session = _Session()
        provider = _Provider(
            [TextPart(text="Hel"), TextPart(text="lo"), StreamDone(stop_reason=StopReason.STOP)]
        )
        engine = loop.create(provider, [], session, system_prompt="be brief")
        events = asyncio.run(_collect(engine.run("hi")))
        kinds = [type(event).__name__ for event in events]
        assert kinds == [
            "AgentStartEvent",
            "TurnStartEvent",
            "TextStartEvent",
            "TextDeltaEvent",
            "TextDeltaEvent",
            "TextEndEvent",
            "TurnEndEvent",
            "AgentEndEvent",
        ]
        assert "".join(e.delta for e in events if isinstance(e, TextDeltaEvent)) == "Hello"
        assert isinstance(events[-1], AgentEndEvent)
        assert isinstance(events[-2], TurnEndEvent)
        assert isinstance(provider.requests[0]["messages"][0], UserMessage)
        assert provider.requests[0]["system_prompt"] == "be brief"
        assert session.messages[0].content == "hi"
        assert session.messages[1].content[0].text == "Hello"
    finally:
        result.close()


def test_steer_adds_a_follow_up_turn():
    result = _load()
    try:
        loop = result.ctx["agentLoop"]
        session = _Session()
        engine = loop.create(
            _Provider([TextPart(text="first"), StreamDone(stop_reason=StopReason.STOP)]),
            [],
            session,
        )
        engine.steer("again")

        async def drive() -> list[Any]:
            seen = []
            async for event in engine.run("go"):
                seen.append(event)
                if isinstance(event, TextEndEvent) and event.text == "first":
                    engine.provider.parts = [
                        TextPart(text="second"),
                        StreamDone(stop_reason=StopReason.STOP),
                    ]
            return seen

        events = asyncio.run(drive())
        assert sum(isinstance(e, TextDeltaEvent) for e in events) == 2
        assert [e.turn for e in events if isinstance(e, TurnEndEvent)] == [1, 2]
        assert isinstance(events[0], AgentStartEvent)
    finally:
        result.close()


def test_replaces_the_stock_loop_in_a_real_composition():
    from ctx.plugins import PluginHost
    from ctx.plugins.builtins import BASE
    from ctx.plugins.discover import discover_plugin, load_plugin

    host = PluginHost(BASE)
    discovered = discover_plugin(EXAMPLE).plugins[0]
    host.add(load_plugin(discovered), row_id="mini-harness")
    ctx = host.mount(isolate=True)
    try:
        assert host.failures == []
        assert type(ctx["agentLoop"]).__name__ == "MiniAgentLoop"
    finally:
        host.dispose()
