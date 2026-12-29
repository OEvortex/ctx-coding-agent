"""Session - persistence layer for agent conversations (the public surface).

The package is split by responsibility:

* :mod:`.entries` -- the persisted entry types and the header/summary models.
* :mod:`.store` -- :class:`Session` itself: persistence, branching, messages,
  token totals and the class-level create/load/list helpers.

Sessions are rows in ``ctx.db`` (see :mod:`ctx.core.store`); the legacy JSONL
shape is only read by the one-way import below.
"""

from __future__ import annotations

from ._legacy import import_legacy_sessions, import_session_file
from .entries import (
    CURRENT_VERSION,
    CompactionEntry,
    CustomMessageEntry,
    EntryBase,
    HarnessStateEntry,
    LeafEntry,
    MessageEntry,
    ModelChangeEntry,
    RevertEntry,
    RuntimeCheckpointEntry,
    SessionEntry,
    SessionHeader,
    SessionInfo,
    SessionInfoEntry,
    SessionTokenTotals,
    SnapshotEntry,
    ThinkingLevelChangeEntry,
)
from .store import Session, SessionMessageCounts

__all__ = [
    "CURRENT_VERSION",
    "CompactionEntry",
    "CustomMessageEntry",
    "EntryBase",
    "HarnessStateEntry",
    "LeafEntry",
    "MessageEntry",
    "ModelChangeEntry",
    "RevertEntry",
    "RuntimeCheckpointEntry",
    "Session",
    "SessionEntry",
    "SessionHeader",
    "SessionInfo",
    "SessionInfoEntry",
    "SessionMessageCounts",
    "SessionTokenTotals",
    "SnapshotEntry",
    "ThinkingLevelChangeEntry",
    "import_legacy_sessions",
    "import_session_file",
]
