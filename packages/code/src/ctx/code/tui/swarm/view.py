"""The read-only snapshot the board draws from: members, posts, events."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from ctx.term import ansi

from .helpers import STATE_ORDER, STATES

#: Distinguishes "no such key" from a cached value that happens to be falsy.
_MISSING = object()


@dataclass
class EventView:
    """One thing a member did: a tool call, or a post on the board.

    ``secs`` is the call's duration once it finishes, and the elapsed time while
    it is still running — so a running call reads ``⚠ bash 2.4s`` and ticks.
    """

    agent: str = ""
    kind: str = "tool"  # tool | say
    label: str = ""
    detail: str = ""
    status: str = "ok"  # run | ok | fail
    clock: str = ""
    at: float = 0.0
    secs: float = 0.0
    channel: str = "main"
    seq: int = 0
    #: The engine record this was drawn from, so the next snapshot can reuse
    #: this view instead of converting the record again (see
    #: :func:`snapshot_from_engine`).
    source: Any = field(default=None, repr=False, compare=False)

    @property
    def running(self) -> bool:
        return self.status == "run"


@dataclass
class MemberView:
    """One agent in the room, as the board draws it."""

    name: str
    role: str = "worker"
    model: str = ""
    state: str = "working"  # working | waiting | stopped | killed | blocked
    channels: tuple[str, ...] = ()
    workspace: str = "inherit"
    turns: int = 0
    age: int = 0
    last_read: int = 0
    added_by: str = "coordinator"
    activity: str = ""
    note: str = ""
    pending_model: str = ""
    #: Newest last: the tool calls this member has made, plus the running one.
    events: tuple[EventView, ...] = ()
    tools: int = 0
    fails: int = 0

    @property
    def channel(self) -> str:
        return self.channels[0] if self.channels else "main"

    @property
    def running(self) -> EventView | None:
        return next((event for event in reversed(self.events) if event.running), None)


@dataclass
class PostView:
    """One thing said on the board."""

    seq: int
    agent: str
    text: str
    channel: str = "main"
    at: str = ""
    #: The timeline's view of this post, built once and carried over when a
    #: snapshot reuses the post (the page redraws every frame).
    _event: Any = field(default=None, repr=False, compare=False)


@dataclass
class Ask:
    """A worker blocked on you: what it wants to run, and the three answers."""

    member: str
    label: str = ""
    target: str = ""
    selected: int = 0

    @property
    def options(self) -> tuple[str, str, str]:
        name = self.label or "it"
        if ansi.width(f"allow {name} for this swarm") <= 34:
            return ("approve once", f"allow {name} for this swarm", "deny")
        return ("approve", "allow always", "deny")

    @property
    def choice(self) -> str:
        """The decision this selection means: ``approve`` / ``allow`` / ``deny``."""
        return ("approve", "allow", "deny")[max(0, min(2, self.selected))]

    def target_line(self, width: int) -> str:
        return ansi.ellipsis(self.target or self.label, max(8, width))


@dataclass
class SwarmView:
    """The whole room, or an empty one when this conversation has no swarm."""

    title: str = ""
    members: list[MemberView] = field(default_factory=list)
    posts: list[PostView] = field(default_factory=list)
    channels: dict[str, str] = field(default_factory=dict)
    dir: str = ""
    #: How long the swarm has been up, in seconds, as of the snapshot.
    elapsed: float = 0.0
    #: The engine this was read from, so a later snapshot knows whether the
    #: views it carries still describe the same room.
    engine: Any = field(default=None, repr=False, compare=False)

    #: Derived lists the page asks for more than once a frame. A snapshot is
    #: rebuilt every frame, so this only ever saves work inside one render --
    #: but the roster is drawn three times and each rebuild sorted it again.
    _derived: dict[tuple, object] = field(default_factory=dict, repr=False, compare=False)

    def _cached(self, key: tuple, build: Any) -> Any:
        """``build()`` once per snapshot per key, however many callers ask.

        The key carries the identity and length of the lists the answer came
        from, so a caller that appends to ``members`` or ``posts`` after a read
        still gets a fresh answer.
        """
        cached = self._derived.get(key, _MISSING)
        if cached is _MISSING:
            cached = build()
            self._derived[key] = cached
        return cached

    @property
    def exists(self) -> bool:
        return bool(self.title or self.members or self.posts)

    @property
    def head(self) -> int:
        return self.posts[-1].seq if self.posts else 0

    def member(self, name: str) -> MemberView | None:
        return self._member_map().get(name)

    def _member_map(self) -> dict[str, MemberView]:
        members = self.members
        return self._cached(
            ("member_map", id(members), len(members)),
            lambda: {member.name: member for member in members},
        )

    def counts(self) -> dict[str, int]:
        out = {name: 0 for name, _glyph, _word in STATES}
        for member in self.members:
            out[member.state] = out.get(member.state, 0) + 1
        return out

    def unread(self, member: MemberView) -> int:
        return max(0, self.head - member.last_read)

    def posts_by(self, name: str) -> list[PostView]:
        posts = self.posts
        return self._cached(
            ("posts_by", name, id(posts), len(posts)),
            lambda: [post for post in posts if post.agent == name],
        )

    def ordered(self) -> list[MemberView]:
        """Working first, then waiting, idle, killed; helpers under their author."""
        return self._cached(("ordered", id(self.members), len(self.members)), self._ordered)

    def _ordered(self) -> list[MemberView]:
        depths: dict[str, int] = {}
        members = self._member_map()

        def depth_of(member: MemberView, seen: frozenset[str] = frozenset()) -> int:
            if member.name in depths:
                return depths[member.name]
            parent = member.added_by
            value = 0
            if parent and parent != "coordinator" and parent not in seen:
                upstream = members.get(parent)
                if upstream is not None:
                    value = 1 + depth_of(upstream, seen | {member.name})
            depths[member.name] = value
            return value

        return sorted(
            self.members, key=lambda m: (STATE_ORDER.get(m.state, 9), depth_of(m), m.name)
        )

    # -- the timeline ------------------------------------------------------

    def events(self) -> list[EventView]:
        """Tool calls and posts, oldest first: the room's own history."""
        return self._cached(("events", *self._event_key()), self._events)

    def _events(self) -> list[EventView]:
        out: list[EventView] = []
        for member in self.members:
            out.extend(member.events)
        for post in self.posts:
            event = post._event
            if event is None:
                event = EventView(
                    agent=post.agent,
                    kind="say",
                    label="board",
                    detail=post.text,
                    channel=post.channel,
                    clock=post.at,
                    seq=post.seq,
                )
                post._event = event
            out.append(event)
        return sorted(out, key=_event_order)

    def timeline(self, channel: str = "all") -> list[EventView]:
        return self._cached(
            ("timeline", channel, *self._event_key()), lambda: self._timeline(channel)
        )

    def _event_key(self) -> tuple:
        return (id(self.members), len(self.members), id(self.posts), len(self.posts))

    def _timeline(self, channel: str) -> list[EventView]:
        events = self.events()
        if channel not in ("all", ""):
            events = [event for event in events if event.channel == channel]
        return events

    @property
    def tool_count(self) -> int:
        return sum(member.tools for member in self.members)

    @property
    def fail_count(self) -> int:
        return sum(member.fails for member in self.members)

    def _tool_marks(self) -> list[float]:
        return self._cached(("marks", *self._event_key()), self._build_tool_marks)

    def _build_tool_marks(self) -> list[float]:
        return [
            event.at
            for member in self.members
            for event in member.events
            if event.kind == "tool" and event.at > 0
        ]

    def series(self, buckets: int = 26, span: float = 60.0) -> list[int]:
        """Tool calls per bucket over the last ``span`` seconds."""
        marks = self._tool_marks()
        if not marks:
            return []
        newest = max(marks)
        out = [0] * buckets
        width = span / max(1, buckets)
        for at in marks:
            age = newest - at
            if 0 <= age < span:
                index = buckets - 1 - int(age // width)
                out[max(0, min(buckets - 1, index))] += 1
        return out

    def rate(self, span: float = 60.0) -> float:
        """Tool calls per minute over the last ``span`` seconds."""
        marks = self._tool_marks()
        if not marks:
            return 0.0
        newest = max(marks)
        recent = sum(1 for at in marks if 0 <= newest - at < span)
        return recent * 60.0 / span


@lru_cache(maxsize=4096)
def _clock_seconds(clock: str) -> float:
    """``HH:MM:SS`` as seconds of the day; unreadable clocks sort first.

    Memoized: the timeline's sort key parses every event's clock, and a room
    of nine hundred events shares a handful of distinct stamps.
    """
    parts = (clock or "").split(":")
    try:
        numbers = [int(part) for part in parts if part.strip()]
    except ValueError:
        return -1.0
    while len(numbers) < 3:
        numbers.insert(0, 0)
    hour, minute, second = numbers[-3:]
    return hour * 3600 + minute * 60 + second


def _event_order(event: EventView) -> tuple[float, int]:
    return (_clock_seconds(event.clock), event.seq)


def _activity_of(member: Any, *, now: float | None = None) -> str:
    """What a live member is doing, from the little the engine knows for certain.

    The running tool call wins: it is the one thing a watcher wants, and it is
    true while it lasts. Otherwise the last thing the member said stands in.
    """
    if getattr(member.row, "killed", False) or member.state == "killed":
        return "killed — its work needs a fresh worker"
    awaiting = getattr(member, "awaiting", "")
    if awaiting:
        return f"needs you · {awaiting}"
    current = getattr(member, "current", None)
    if current is not None:
        label = getattr(current, "label", "") or "tool"
        detail = " ".join(str(getattr(current, "detail", "") or "").split())
        return f"{label} {detail}".strip()
    if member.state == "waiting":
        return f"parked in board wait · since #{member.row.last_read_seq}"
    if member.state == "stopped":
        return "between turns · a post naming it wakes it"
    if getattr(member, "pending_model", ""):
        return f"switching to {member.pending_model} at its next turn"
    stream = " ".join((getattr(member, "stream", "") or "").split())
    text = stream or " ".join((getattr(member, "last_text", "") or "").split())
    if text:
        return text[:160]
    return "working"


def _event_from_activity(event: Any, *, now: float) -> EventView:
    """One engine-side activity record, as the page draws it."""
    started = float(getattr(event, "at", 0.0) or 0.0)
    status = str(getattr(event, "status", "ok") or "ok")
    took = float(getattr(event, "took", 0.0) or 0.0)
    if status == "run" and started:
        took = max(0.0, now - started)
    return EventView(
        agent=str(getattr(event, "agent", "") or ""),
        kind=str(getattr(event, "kind", "tool") or "tool"),
        label=str(getattr(event, "label", "") or ""),
        detail=" ".join(str(getattr(event, "detail", "") or "").split())[:160],
        status=status,
        clock=time.strftime("%H:%M:%S", time.localtime(started)) if started else "",
        at=started,
        secs=took,
        channel=str(getattr(event, "channel", "main") or "main"),
        source=event,
    )


def _reused_events(previous: SwarmView | None, engine: Any) -> dict[str, dict[int, EventView]]:
    """The previous snapshot's events per member, keyed by the record they came from.

    A finished tool call never changes, so a snapshot taken a frame later can
    carry the view it already built instead of converting four hundred records
    again. A running call is left out: its elapsed time is what changes.
    """
    out: dict[str, dict[int, EventView]] = {}
    if previous is None or previous.engine is not engine:
        return out
    for member in previous.members:
        out[member.name] = {
            id(event.source): event
            for event in member.events
            if event.source is not None and not event.running
        }
    return out


def _reused_posts(previous: SwarmView | None, engine: Any) -> dict[int, PostView]:
    """The previous snapshot's posts by sequence number, when it is the same room."""
    if previous is None or previous.engine is not engine:
        return {}
    return {post.seq: post for post in previous.posts}


def snapshot_from_engine(
    engine: Any, *, now: float | None = None, previous: SwarmView | None = None
) -> SwarmView:
    """Read a live :class:`ctx.code.swarm.SwarmEngine` into the page's own shape.

    ``previous`` is the last snapshot taken from the same engine. Posts are
    written once and finished calls never change, so their views are carried
    over rather than rebuilt: the page redraws twenty times a second, and
    re-converting every post it has ever shown was most of that cost.
    """
    if engine is None:
        return SwarmView()
    now = time.time() if now is None else now
    board = engine.board
    seen_events = _reused_events(previous, engine)
    members: list[MemberView] = []
    for name, live in engine.members.items():
        row = live.row
        started = getattr(live, "started_at", 0.0) or 0.0
        channel = row.channels[0] if row.channels else "main"
        seen = seen_events.get(name, {})
        events: list[EventView] = []
        for event in getattr(live, "activity", ()):
            # Only a record that is still the one the view was built from, and
            # still in the state it was drawn in, may be carried over.
            cached = seen.get(id(event))
            still_current = (
                cached is not None
                and cached.source is event
                and cached.status == getattr(event, "status", "ok")
            )
            if still_current:
                events.append(cached)
            else:
                events.append(_event_from_activity(event, now=now))
        current = getattr(live, "current", None)
        if current is not None:
            running = _event_from_activity(current, now=now)
            running.agent = name
            running.channel = channel
            events.append(running)
        for event in events:
            event.agent = event.agent or name
        members.append(
            MemberView(
                name=name,
                role=row.role,
                model=row.model or "",
                state=(
                    "killed"
                    if row.killed
                    else ("blocked" if getattr(live, "awaiting", "") else live.state)
                ),
                channels=tuple(row.channels),
                workspace=row.workspace,
                turns=getattr(live, "turns", 0),
                age=int(max(0.0, now - started) // 60) if started else 0,
                last_read=row.last_read_seq,
                added_by=row.added_by or "coordinator",
                activity=_activity_of(live, now=now),
                note=row.note,
                pending_model=getattr(live, "pending_model", ""),
                events=tuple(events),
                tools=int(getattr(live, "tools", 0) or 0),
                fails=int(getattr(live, "fails", 0) or 0),
            )
        )
    seen_posts = _reused_posts(previous, engine)
    posts: list[PostView] = []
    for post in board.since(0):
        cached = seen_posts.get(post.seq)
        if cached is not None and cached.agent == post.agent and cached.text == post.text:
            posts.append(cached)
            continue
        posts.append(
            PostView(
                post.seq,
                post.agent,
                post.text,
                post.channel,
                post.time[-8:] if len(post.time) >= 8 else post.time[-5:],
            )
        )
    return SwarmView(
        title=engine.board.title or "swarm",
        members=members,
        posts=posts,
        channels={
            name: (getattr(spec, "topic", "") or str(spec or ""))
            for name, spec in board.channels.items()
        },
        dir=str(engine.dir),
        elapsed=max(0.0, now - float(getattr(engine, "created_at", 0.0) or now)),
        engine=engine,
    )


# ---------------------------------------------------------------------------
# the page
# ---------------------------------------------------------------------------
