"""Small shared pieces of a turn: stream state, chunk outcomes, token count."""

from __future__ import annotations

from enum import Enum, StrEnum, auto

_TOOL_ARGS_TOKEN_DISPLAY_THRESHOLD = 20
_TOOL_ARGS_TOKEN_CHUNK_UPDATE_INTERVAL = 4


def _count_tokens(text: str) -> int:
    return len(text) // 4


class StreamState(StrEnum):
    THINK = "think"
    TEXT = "text"
    TOOL_CALL = "tool_call"


class _ChunkOutcome(Enum):
    CHUNK = auto()
    EXHAUSTED = auto()
    CANCELLED = auto()
    STALLED = auto()
