"""Stream-chunk handling for a turn: think/text parts, tool-call assembly."""

from __future__ import annotations

import json
from typing import Any

from ctx.agent.hooks.agent_hook import AgentHookContext
from ctx.ai.streaming_json import ToolCallArgumentsStream
from ctx.core.events import (
    ErrorEvent,
    StreamEvent,
    TextDeltaEvent,
    TextEndEvent,
    TextStartEvent,
    ThinkingDeltaEvent,
    ThinkingEndEvent,
    ThinkingStartEvent,
    ToolArgsDeltaEvent,
    ToolArgsTokenUpdateEvent,
    ToolStartEvent,
)
from ctx.protocol.types import (
    StopReason,
    StreamDone,
    StreamError,
    TextContent,
    TextPart,
    ThinkingContent,
    ThinkPart,
    ToolCallDelta,
    ToolCallEnd,
    ToolCallStart,
)

from .turn_state import (
    _TOOL_ARGS_TOKEN_CHUNK_UPDATE_INTERVAL,
    _TOOL_ARGS_TOKEN_DISPLAY_THRESHOLD,
    StreamState,
    _count_tokens,
)


class _ChunkHandlers:
    """Chunk-level assembly, mixed into :class:`_TurnRunner`."""

    # Attributes the host class (_TurnRunner, in turn.py) provides.
    _turn: int
    _content: list
    _tool_call_count: int
    _active_tool_calls: dict[int, dict]
    _pending_tool_calls: list[dict]
    _tool_arg_counters: dict[int, tuple[int, int]]

    def _queue_hook(self, method: str, *args: Any) -> None: ...

    def _handle_chunk(self, chunk: object) -> list[StreamEvent]:
        match chunk:
            case ThinkPart(think=t, signature=sig):
                self._queue_hook("emit_reasoning", t)
                return self._on_think_part(t, sig)
            case TextPart(text=t):
                self._queue_hook("on_stream", AgentHookContext(turn=self._turn, iteration=0), t)
                return self._on_text_part(t)
            case ToolCallStart(id=id, name=name, index=index, arguments=initial_arguments):
                return self._on_tool_call_start(id, name, index, initial_arguments)
            case ToolCallDelta(
                index=index,
                arguments_delta=delta,
                replace=replace,
                partial_arguments=partial,
                id=late_id,
                name=late_name,
            ):
                return self._on_tool_call_delta(index, delta, replace, partial, late_id, late_name)
            case ToolCallEnd(index=index, arguments=final_args, arguments_error=arg_error):
                return self._on_tool_call_end(index, final_args, arg_error)
            case StreamDone(stop_reason=reason):
                self._stop_reason = reason
                return self._finalize_current_state()
            case StreamError(error=err, truncated=cut):
                self._stop_reason = StopReason.ERROR
                if cut:
                    # Recorded, not reported: _run_with_recovery decides whether
                    # this becomes a continuation or a visible failure.
                    self._truncated = True
                    self._truncation_error = err
                    return []
                return [ErrorEvent(error=err)]
        return []

    def _on_think_part(self, think: str, signature: str | None) -> list[StreamEvent]:
        # Anthropic can emit signature-only ThinkParts (redacted/
        # encrypted reasoning with no plain-text). Capture the
        # signature but don't open a thinking UI block, otherwise
        # the renderer shows an empty bordered stub. Also trim any
        # leading whitespace from the first visible thinking delta;
        # Anthropic may emit an initial empty/space delta.
        if self._current_state != StreamState.THINK:
            think = think.lstrip()
            if not think:
                if signature:
                    self._think_signature = signature
                return []

        events: list[StreamEvent] = []
        if self._current_state and self._current_state != StreamState.THINK:
            events.extend(self._finalize_current_state())

        if self._current_state != StreamState.THINK:
            events.append(ThinkingStartEvent())

        self._current_state = StreamState.THINK
        self._think_buffer.append(think)
        if signature:
            self._think_signature = signature

        events.append(ThinkingDeltaEvent(delta=think))
        return events

    def _on_text_part(self, text: str) -> list[StreamEvent]:
        # Skip whitespace-only text that would start a new (empty)
        # content block — prevents phantom gaps between thinking
        # and tool-call blocks.
        if not text.strip() and self._current_state != StreamState.TEXT:
            return []

        events: list[StreamEvent] = []
        if self._current_state and self._current_state != StreamState.TEXT:
            events.extend(self._finalize_current_state())

        if self._current_state != StreamState.TEXT:
            events.append(TextStartEvent())

        self._current_state = StreamState.TEXT
        self._text_buffer.append(text)

        events.append(TextDeltaEvent(delta=text))
        return events

    def _on_tool_call_start(
        self, tool_call_id: str, name: str, index: int, initial_arguments: dict | None
    ) -> list[StreamEvent]:
        self._tool_call_count += 1
        events: list[StreamEvent] = []
        if self._current_state and self._current_state != StreamState.TOOL_CALL:
            events.extend(self._finalize_current_state())

        initial_arguments_json = ""
        if initial_arguments:
            try:
                initial_arguments_json = json.dumps(initial_arguments)
            except (TypeError, ValueError):
                initial_arguments_json = ""

        self._current_state = StreamState.TOOL_CALL
        self._active_tool_calls[index] = {
            "index": index,
            "id": tool_call_id,
            "name": name,
            "arguments": initial_arguments_json,
            "initial_arguments": initial_arguments or {},
        }

        events.append(ToolStartEvent(tool_call_id=tool_call_id, tool_name=name))
        return events

    def _find_tool_call_data(self, index: int) -> dict | None:
        """Locate a tool call's stream data by provider index.

        Calls live in ``_active_tool_calls`` while streaming and move to
        ``_pending_tool_calls`` at finalize; the dicts are shared, so either
        lookup sees provider-final fields written before the move.
        """
        data = self._active_tool_calls.get(index)
        if data is not None:
            return data
        for pending in self._pending_tool_calls:
            if pending.get("index") == index:
                return pending
        return None

    def _on_tool_call_delta(
        self,
        index: int,
        delta: str,
        replace: bool,
        partial_arguments: dict | None = None,
        late_id: str | None = None,
        late_name: str | None = None,
    ) -> list[StreamEvent]:
        tool_call = self._find_tool_call_data(index)
        if not tool_call:
            return []

        # Identity can arrive after the start part on some providers.
        if late_id:
            tool_call["id"] = late_id
        if late_name:
            tool_call["name"] = late_name
        if partial_arguments is None:
            # The provider streamed raw fragments without a parsed snapshot
            # (Devin before it computed partials, batch-style tool_calls
            # chunks, any future transport that omits them). Derive the
            # snapshot here from the accumulated text — the UI renders the
            # streaming patch diff from partials alone, so without this
            # those providers show nothing until the call ends. The stream
            # is seeded from the text stored so far, then fed this delta;
            # it stays in sync through later appends/replaces.
            stream = tool_call.get("_args_stream")
            if stream is None:
                stream = ToolCallArgumentsStream()
                if tool_call["arguments"]:
                    stream.append(tool_call["arguments"])
                tool_call["_args_stream"] = stream
            if replace:
                _, partial_arguments = stream.replace(delta)
            else:
                partial_arguments = stream.append(delta)
        if partial_arguments is not None:
            tool_call["partial_arguments"] = partial_arguments

        if replace:
            tool_call["arguments"] = delta
            chunk_count, token_count = 0, 0
        else:
            tool_call["arguments"] += delta
            chunk_count, token_count = self._tool_arg_counters.get(index, (0, 0))

        events: list[StreamEvent] = [
            ToolArgsDeltaEvent(
                tool_call_id=tool_call["id"], delta=delta, partial_arguments=partial_arguments
            )
        ]

        # Count tokens and fire update event every Nth chunk after threshold tokens
        chunk_count += 1
        token_count += _count_tokens(delta)
        self._tool_arg_counters[index] = (chunk_count, token_count)

        if (
            token_count > _TOOL_ARGS_TOKEN_DISPLAY_THRESHOLD
            and chunk_count % _TOOL_ARGS_TOKEN_CHUNK_UPDATE_INTERVAL == 0
        ):
            events.append(
                ToolArgsTokenUpdateEvent(
                    tool_call_id=tool_call["id"],
                    tool_name=tool_call["name"],
                    token_count=token_count,
                )
            )
        return events

    def _on_tool_call_end(
        self, index: int, arguments: dict, arguments_error: str | None
    ) -> list[StreamEvent]:
        """Record a provider's final parse of one tool call's arguments.

        The raw-delta accumulator stays the fallback; when the provider sends a
        ``ToolCallEnd`` its repaired parse (or parse error) wins at finalize.
        """
        tool_call = self._find_tool_call_data(index)
        if tool_call is None:
            return []
        tool_call["ended"] = True
        tool_call["final_arguments"] = arguments
        tool_call["arguments_error"] = arguments_error
        return []

    def _finalize_current_state(self, include_empty: bool = True) -> list[StreamEvent]:
        events: list[StreamEvent] = []

        if self._current_state == StreamState.THINK:
            full_thinking = "".join(self._think_buffer)
            if include_empty or full_thinking:
                self._content.append(
                    ThinkingContent(thinking=full_thinking, signature=self._think_signature)
                )
                events.append(
                    ThinkingEndEvent(thinking=full_thinking, signature=self._think_signature)
                )
            self._think_buffer = []
            self._think_signature = None
        elif self._current_state == StreamState.TEXT:
            full_text = "".join(self._text_buffer)
            from ctx.ai.tool_parser import extract_text_and_tool_calls, has_text_tool_calls

            if has_text_tool_calls(full_text):
                cleaned_text, parsed_calls = extract_text_and_tool_calls(full_text)
                if include_empty or cleaned_text:
                    self._content.append(TextContent(text=cleaned_text))
                    events.append(TextEndEvent(text=cleaned_text))

                for tc in parsed_calls:
                    import uuid

                    self._tool_call_count += 1
                    tc_id = f"call_{uuid.uuid4().hex[:12]}"
                    tc_data = {
                        "id": tc_id,
                        "name": tc["name"],
                        "arguments": json.dumps(tc["arguments"]),
                        "initial_arguments": tc["arguments"],
                    }
                    self._pending_tool_calls.append(tc_data)
                    events.append(ToolStartEvent(tool_call_id=tc_id, tool_name=tc["name"]))
            else:
                if include_empty or full_text:
                    self._content.append(TextContent(text=full_text))
                    events.append(TextEndEvent(text=full_text))
            self._text_buffer = []
        elif self._current_state == StreamState.TOOL_CALL and self._active_tool_calls:
            self._pending_tool_calls.extend(self._active_tool_calls.values())
            self._active_tool_calls.clear()
            self._tool_arg_counters.clear()

        self._current_state = None
        return events

    # -- Phase 3: execute collected tool calls ---------------------------------
