"""The engine's small records: its error, activity events, members, spawn requests."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from ctx.code.swarm import mentions as mn
from ctx.code.swarm.board import MAIN, STOPPED, MemberRow


class SwarmError(RuntimeError):
    """A swarm operation the model asked for and cannot have."""


@dataclass
class ActivityEvent:
    """One tool call a member made, as the board page lists it.

    ``status`` is ``run`` while the call is in flight, then ``ok`` or ``fail``;
    ``took`` is the wall-clock seconds it held the member up.
    """

    kind: str = "tool"
    label: str = ""
    detail: str = ""
    status: str = "run"
    at: float = 0.0
    took: float = 0.0
    output: str = ""
    channel: str = MAIN


@dataclass
class Member:
    """One live worker, or the coordinator."""

    name: str
    role: str
    brief: str = ""
    model: str = ""
    row: MemberRow = field(default_factory=lambda: MemberRow(name=""))
    session: Any = None
    agent: Any = None
    task: asyncio.Task[Any] | None = None
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    state: str = STOPPED
    turns: int = 0
    last_text: str = ""
    error: str | None = None
    parked: bool = False
    started_at: float = 0.0
    #: Where this member works: the coordinator's cwd unless it owns a workspace.
    cwd: str = ""
    workspace_repo: str = ""
    #: Applies at the member's next turn (a model switch never lands mid-turn).
    pending_model: str = ""
    fork_from: str = ""
    #: The tool call this member is blocked on, while a human reviews it
    #: (``""`` when nothing is pending). The board shows it as "needs you".
    awaiting: str = ""
    #: The tool calls this member has made, oldest first: the board's activity
    #: column, and the only live view of what a worker is actually doing.
    activity: list[ActivityEvent] = field(default_factory=list)
    #: The call in flight right now, listed before it finishes so a watcher sees
    #: the swarm move rather than its results.
    current: ActivityEvent | None = None
    tools: int = 0
    fails: int = 0
    #: The reply being written, bounded, for the card's live line.
    stream: str = ""

    @property
    def killed(self) -> bool:
        return self.row.killed

    @property
    def alive(self) -> bool:
        return not self.row.killed and self.task is not None and not self.task.done()

    @property
    def channels(self) -> list[str]:
        return self.row.channels

    @property
    def added_by(self) -> str:
        return self.row.added_by or mn.COORDINATOR


@dataclass
class SpawnRequest:
    """Everything needed to build one worker, resolved before the task starts."""

    name: str
    role: str
    brief: str
    model: str
    channels: list[str] = field(default_factory=list)
    workspace: str = "inherit"
    fork: str = ""
    added_by: str = mn.COORDINATOR
