"""The persisted entry types of a session, and the header/summary models."""

from __future__ import annotations

import builtins
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from ctx.protocol.types import Message

CURRENT_VERSION = 1


class SessionHeader(BaseModel):
    type: Literal["header"] = "header"
    version: int = CURRENT_VERSION
    id: str
    timestamp: str
    cwd: str
    system_prompt: str | None = None
    tools: builtins.list[str] | None = None
    initial_thinking_level: str = "high"


class EntryBase(BaseModel):
    id: str
    parent_id: str | None
    timestamp: str


class MessageEntry(EntryBase):
    type: Literal["message"] = "message"
    message: Message


class ThinkingLevelChangeEntry(EntryBase):
    type: Literal["thinking_level_change"] = "thinking_level_change"
    thinking_level: str


class ModelChangeEntry(EntryBase):
    type: Literal["model_change"] = "model_change"
    provider: str
    model_id: str
    base_url: str | None = None


class CompactionEntry(EntryBase):
    type: Literal["compaction"] = "compaction"
    summary: str
    first_kept_entry_id: str  # Retained for compaction metadata; messages use entry order.
    tokens_before: int
    tokens_after: int | None = None
    details: dict[str, Any] | None = None
    #: Entry id where the verbatim recent tail starts (None = legacy compaction
    #: with no preserved messages). Kept as a field so resumed sessions work.
    preserved_from_id: str | None = None
    preserved_tokens: int = 0


class CustomMessageEntry(EntryBase):
    type: Literal["custom_message"] = "custom_message"
    custom_type: str
    content: str
    display: bool = True
    details: dict[str, Any] | None = None


#: Custom entry whose content is model-facing rather than audit-only.
#:
#: Most custom entries (handoff links, audit records) exist for the transcript
#: and must never reach the provider. A refinement notice was the
#: exception -- the model was meant to read it, so `Session.messages` converted
#: it back into a conversation message. Nothing writes one any more, but the
#: read path stays so a session recorded before the harness was removed still
#: shows the notices the model was given at the time.
REFINEMENT_NOTICE_CUSTOM_TYPE = "refinement_notice"

#: Custom entry charging a sub-agent's token usage to the session that
#: dispatched it. Not model-facing and not display-facing: it exists so
#: `Session.token_totals` can report what this session actually cost, which a
#: sub-agent's own session log cannot contribute.
SUBAGENT_USAGE_CUSTOM_TYPE = "subagent_usage"


class HarnessStateEntry(EntryBase):
    """Retired: the continual-harness write record.

    Kept so a session file written before the harness was removed still parses.
    An old branch will replay these entries and find them inert -- nothing reads
    the state any more. The model validates any ``{"type": "harness_state"}``
    record it meets, so deleting the class would make those sessions
    unloadable, which is a worse outcome than carrying a few dead lines.
    """

    type: Literal["harness_state"] = "harness_state"
    set: dict[str, dict[str, Any]] = field(default_factory=dict)
    delete: builtins.list[str] = field(default_factory=list)
    refinements: builtins.list[dict[str, Any]] = field(default_factory=list)


class SessionInfoEntry(EntryBase):
    type: Literal["session_info"] = "session_info"
    name: str | None = None


class LeafEntry(EntryBase):
    type: Literal["leaf"] = "leaf"
    target_id: str | None = None


class SnapshotEntry(EntryBase):
    """The workspace capture pair around one model turn.

    ``start`` and ``end`` are tree ids in ctx's snapshot store; ``files`` lists
    the paths that changed between them. Undoing a prompt restores each file
    from the ``start`` tree of its earliest change.
    """

    type: Literal["snapshot"] = "snapshot"
    start: str
    end: str | None = None
    files: builtins.list[str] = field(default_factory=list)


class RevertEntry(EntryBase):
    """One staged undo: the prompt it rewound to and the files it restored.

    Its parent is the entry before the unwound prompt, so it becomes the leaf
    and the undone messages drop out of the active branch. ``previous_leaf_id``
    is where the branch was, for redo; ``snapshot`` is the tree captured right
    before the files were restored, so redo can put them back.
    """

    type: Literal["revert"] = "revert"
    target_id: str
    previous_leaf_id: str | None = None
    snapshot: str | None = None
    files: builtins.list[str] = field(default_factory=list)


class RuntimeCheckpointEntry(EntryBase):
    """Snapshot of partial in-flight turn state for cancel/resume.

    Written while a turn runs (after each tool batch) and cleared when the
    turn completes normally. If the user cancels (``/stop``) mid-turn, the
    latest active checkpoint is what resume restores — so partial assistant
    text / tool results aren't lost. Old readers ignore unknown ``type``.
    """

    type: Literal["runtime_checkpoint"] = "runtime_checkpoint"
    is_active: bool = True
    partial_content: builtins.list[dict[str, Any]] = field(default_factory=list)
    tool_results: builtins.list[dict[str, Any]] = field(default_factory=list)
    text_so_far: str = ""


SessionEntry = (
    MessageEntry
    | ThinkingLevelChangeEntry
    | ModelChangeEntry
    | CompactionEntry
    | CustomMessageEntry
    | HarnessStateEntry
    | SessionInfoEntry
    | LeafEntry
    | SnapshotEntry
    | RevertEntry
    | RuntimeCheckpointEntry
)


class SessionInfo(BaseModel):
    id: str
    path: Path
    cwd: str
    name: str | None = None
    created: datetime
    modified: datetime
    message_count: int
    first_message: str
    parent_session_id: str | None = None


@dataclass(frozen=True)
class SessionTokenTotals:
    input_tokens: int = 0
    output_tokens: int = 0
    context_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
        )


ENTRY_TYPES: dict[str, type[SessionEntry]] = {
    "message": MessageEntry,
    "thinking_level_change": ThinkingLevelChangeEntry,
    "model_change": ModelChangeEntry,
    "compaction": CompactionEntry,
    "custom_message": CustomMessageEntry,
    "harness_state": HarnessStateEntry,
    "session_info": SessionInfoEntry,
    "leaf": LeafEntry,
    "snapshot": SnapshotEntry,
    "revert": RevertEntry,
    "runtime_checkpoint": RuntimeCheckpointEntry,
}
