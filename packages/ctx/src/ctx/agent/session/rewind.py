"""Undo and redo over the snapshot entries of a session branch.

Undo picks the last user turn on the active branch, restores every file the
following model turns changed to the state before the first turn that touched
it, then branches the session back to before that prompt and records a
:class:`RevertEntry` so redo can put both the files and the branch back.

A new prompt appended after an undo continues from the reverted branch, which
is the same as committing the undo: the reverted turns stay in the append-only
log but are no longer on the active branch.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol

from ctx.protocol.types import Message, TextContent, UserMessage

from .entries import MessageEntry, RevertEntry, SnapshotEntry
from .store import Session


class SnapshotBackend(Protocol):
    """Anything that can capture and restore worktree trees."""

    def capture(self) -> str | None: ...

    def restore(self, files: Mapping[str, str]) -> list[str]: ...


#: User-shaped messages ctx injects itself; they are not prompts to undo.
_SYNTHETIC_TAGS = ("ctx:background-task-completion", "ctx:skills-refresh")


@dataclass(frozen=True)
class UndoPlan:
    """What undoing the last user turn will do."""

    target_entry_id: str
    prompt: str
    parent_id: str | None
    files: dict[str, str] = field(default_factory=dict)


def message_text(message: Message) -> str | None:
    """The text of a user message, or None when it carries no words."""
    if not isinstance(message, UserMessage):
        return None
    content = message.content
    if isinstance(content, str):
        text = content
    else:
        text = "".join(part.text for part in content if isinstance(part, TextContent))
    return text if text.strip() else None


def _entry_prompt(entry: object) -> str | None:
    if not isinstance(entry, MessageEntry):
        return None
    return message_text(entry.message)


def plan_undo(session: Session) -> UndoPlan | None:
    """Plan the undo of the last user prompt on the active branch."""
    branch = session.active_entries
    for index in range(len(branch) - 1, -1, -1):
        entry = branch[index]
        prompt = _entry_prompt(entry)
        if prompt is None or any(tag in prompt[:120] for tag in _SYNTHETIC_TAGS):
            continue
        files: dict[str, str] = {}
        for later in branch[index + 1 :]:
            if not isinstance(later, SnapshotEntry):
                continue
            for path in later.files:
                files.setdefault(path, later.start)
        return UndoPlan(
            target_entry_id=entry.id, prompt=prompt, parent_id=entry.parent_id, files=files
        )
    return None


def active_revert(session: Session) -> RevertEntry | None:
    """The revert staged at the tip of the active branch, if any."""
    branch = session.active_entries
    if not branch:
        return None
    last = branch[-1]
    return last if isinstance(last, RevertEntry) else None


def stage_undo(session: Session, store: SnapshotBackend) -> UndoPlan | None:
    """Rewind the branch and restore the files the undone turns changed."""
    plan = plan_undo(session)
    if plan is None:
        return None
    previous_leaf = session.leaf_id
    original = store.capture() if plan.files else None
    if plan.files:
        store.restore(plan.files)
    session.move_to(plan.parent_id)
    session.append_revert(
        target_id=plan.target_entry_id,
        previous_leaf_id=previous_leaf,
        snapshot=original,
        files=sorted(plan.files),
    )
    return plan


def redo(session: Session, store: SnapshotBackend) -> RevertEntry | None:
    """Undo the last staged undo: restore its files and return to its branch."""
    revert = active_revert(session)
    if revert is None:
        return None
    if revert.snapshot and revert.files:
        store.restore(dict.fromkeys(revert.files, revert.snapshot))
    session.move_to(revert.previous_leaf_id)
    return revert
