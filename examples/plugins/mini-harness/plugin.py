"""mini-harness — a complete agent harness in one plugin row.

The stock harness builds an engine from :class:`ctx.agent.loop.Agent` behind the
``ctx.agentLoop`` service. Providing that key from a later row replaces the
whole loop: this plugin is a tiny chat engine that streams the provider's reply
as the same events the TUI already paints. No tools, no compaction, no turn
stages — just the smallest engine that satisfies the contract.

Install it and the composition boots with this loop instead of the stock one::

    ctx plugin install dir:"$PWD/examples/plugins/mini-harness"
    vx
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from ctx.agent.session import Session
from ctx.core.events import (
    AgentEndEvent,
    AgentStartEvent,
    ErrorEvent,
    TextDeltaEvent,
    TextEndEvent,
    TextStartEvent,
    ThinkingDeltaEvent,
    ThinkingEndEvent,
    ThinkingStartEvent,
    TurnEndEvent,
    TurnStartEvent,
)
from ctx.plugins import plugin
from ctx.protocol.types import (
    AssistantMessage,
    StopReason,
    StreamDone,
    StreamError,
    TextContent,
    TextPart,
    ThinkPart,
    UserMessage,
)
from pydantic import BaseModel


class Config(BaseModel):
    max_tokens: int = 1024
    temperature: float | None = None


@dataclass
class EngineConfig:
    """The two fields the runtime writes onto ``agent.config``."""

    context_window: int | None = None
    max_output_tokens: int | None = None


class MiniEngine:
    """The whole loop: one model call per turn, streamed as TUI events."""

    def __init__(
        self,
        provider: Any,
        tools: list[Any],
        session: Session,
        *,
        config: Config | None = None,
        **kwargs: Any,
    ) -> None:
        self.provider = provider
        self.tools = list(tools or [])
        self.session = session
        self.cwd = kwargs.get("cwd")
        self.system_prompt = kwargs.get("system_prompt") or ""
        self.config = EngineConfig()
        self._settings = config or Config()
        self._steered: list[str] = []

    def steer(self, message: Any) -> None:
        self._steered.append(message if isinstance(message, str) else str(message))

    def interject(self, text: str) -> None:
        self._steered.append(text)

    async def run(
        self,
        query: str,
        images: list[Any] | None = None,
        cancel_event: Any = None,
        steer_event: Any = None,
    ) -> AsyncIterator[Any]:
        self.session.append_message(UserMessage(content=query))
        yield AgentStartEvent()
        turn = 0
        stop = StopReason.STOP
        while True:
            turn += 1
            yield TurnStartEvent(turn=turn)
            text = ""
            thinking = ""
            text_open = False
            thinking_open = False
            stream = await self.provider.stream(
                self.session.messages,
                system_prompt=self.system_prompt or None,
                max_tokens=self._settings.max_tokens,
                temperature=self._settings.temperature,
            )
            try:
                async for part in stream:
                    if cancel_event is not None and cancel_event.is_set():
                        stop = StopReason.INTERRUPTED
                        break
                    if isinstance(part, TextPart):
                        if not text_open:
                            yield TextStartEvent()
                            text_open = True
                        text += part.text
                        yield TextDeltaEvent(delta=part.text)
                    elif isinstance(part, ThinkPart):
                        if not thinking_open:
                            yield ThinkingStartEvent()
                            thinking_open = True
                        thinking += part.think
                        yield ThinkingDeltaEvent(delta=part.think)
                    elif isinstance(part, StreamError):
                        yield ErrorEvent(error=part.error)
                        stop = StopReason.ERROR
                        break
                    elif isinstance(part, StreamDone):
                        stop = part.stop_reason or stop
            finally:
                close = getattr(stream, "aclose", None)
                if close is not None:
                    with contextlib.suppress(Exception):
                        await close()
            if thinking_open:
                yield ThinkingEndEvent(thinking=thinking)
            if text_open:
                yield TextEndEvent(text=text)
            message = AssistantMessage(
                content=[TextContent(text=text)] if text else [], stop_reason=stop
            )
            if text or thinking:
                self.session.append_message(message)
            yield TurnEndEvent(turn=turn, assistant_message=message, stop_reason=stop)
            if not self._steered or stop in (StopReason.INTERRUPTED, StopReason.ERROR):
                break
            self.session.append_message(UserMessage(content=self._steered.pop(0)))
        yield AgentEndEvent(stop_reason=stop, total_turns=turn)


class MiniAgentLoop:
    """``ctx.agentLoop`` — builds and runs :class:`MiniEngine`."""

    def __init__(self, config: Config | None = None) -> None:
        self._config = config or Config()
        self._engines: list[MiniEngine] = []

    def create(self, provider: Any, tools: list[Any], session: Any, **kwargs: Any) -> MiniEngine:
        engine = MiniEngine(provider, tools, session, config=self._config, **kwargs)
        self._engines.append(engine)
        return engine

    async def run(self, engine: MiniEngine, query: str, **kwargs: Any) -> AsyncIterator[Any]:
        return engine.run(query, **kwargs)

    def active(self) -> list[MiniEngine]:
        return list(self._engines)


@plugin(name="mini-harness", inject=("tools",), config=Config)
def apply(ctx, config: Config) -> None:
    """Replace the harness: the last provider of ``agentLoop`` wins.

    Injects only ``tools`` so the composition's registry exists; this row is
    discovered after the ``base`` bundle, so it mounts after the stock
    ``agent-loop`` row and its ``agentLoop`` is the one the runtime resolves.
    """
    ctx.provide("agentLoop", MiniAgentLoop(config))


PLUGIN = apply
