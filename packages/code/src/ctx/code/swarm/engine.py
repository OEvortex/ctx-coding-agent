"""The swarm engine: several real agents, one board, woken by @mentions.

A swarm is not a loop that calls a sub-agent N times. Each member is a full
:class:`ctx.agent.loop.Agent` with its own session, its own transcript and its
own turn loop, running concurrently on this process's event loop. What they
share is a :class:`~ctx.code.swarm.board.Board`: an append-only feed of numbered
posts, split into channels. A member that has nothing to do *parks* by calling
``board{action:"wait"}`` — the tool blocks inside the member's own turn until a
post names it — so an idle swarm costs no tokens at all.

The coordinator is the conversation itself: it posts, reads, and waits with the
same tools, under the roster name ``coordinator``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ctx.code.swarm import mentions as mn
from ctx.code.swarm.board import (
    KILLED,
    MAIN,
    STOPPED,
    WAITING,
    WORKING,
    Board,
    MemberRow,
    Post,
    format_mention,
    render_posts,
)
from ctx.code.swarm.engine_runtime import (
    MAX_ACTIVITY,
    SEE_ALL_ROLES,
    WORKER_PROMPT,
    WORKSPACES,
    _WorkerRuntime,
)
from ctx.code.swarm.engine_support import (
    _clean_name,
    _valid_channel,
    close_all_engines,
    current_engine,
    default_swarm_dir,
    engine_for,
    forget_engine,
    peek_engine,
    resolve_api_and_base_url,
    worker_tools,
)
from ctx.code.swarm.engine_types import ActivityEvent, Member, SpawnRequest, SwarmError

log = logging.getLogger("ctx.code.swarm")

#: A swarm larger than this is a crowd: every post wakes every member it names,
#: and each member burns quota whether or not it has work.
MAX_MEMBERS = 8

#: Turns a member gets in one run before the harness stops it.
MAX_TURNS = 600


#: Tool calls the board keeps per member: enough for the activity column, not a
#: transcript (the session already has one).
class SwarmEngine(_WorkerRuntime):
    """Members, the board between them, and the wake rules."""

    def __init__(self, parent_ctx: Any, root: Path | None = None, title: str = "") -> None:
        self.parent = parent_ctx
        self.board = Board(root or default_swarm_dir(parent_ctx), title=title)
        self.board.load()
        self.coordinator = Member(
            name=mn.COORDINATOR,
            role=mn.COORDINATOR,
            brief="",
            model=str(getattr(parent_ctx, "model", "") or ""),
            row=MemberRow(name=mn.COORDINATOR, role=mn.COORDINATOR, state=WORKING),
            cwd=str(getattr(parent_ctx, "cwd", "") or ""),
        )
        self.members: dict[str, Member] = {}
        self._lock = asyncio.Lock()
        self._closed = False
        self.created_at = time.time()
        self._all_idle_callback: Callable[[], None] | None = None
        self._all_idle_notified = False
        #: ``async (member, event) -> ApprovalResponse | None``, installed by an
        #: interactive UI that wants to review what workers run. ``None`` keeps
        #: the unattended default: approve, because the brief is the permission.
        self.approval_hook: Any = None
        #: ``(post) -> None``, installed by a host that owns a *busy* coordinator.
        #: A parked coordinator reads a mention as its ``board.wait`` result; one
        #: mid-turn has no wait to return from, so the host is handed the post to
        #: inject before its next model call. ``None`` leaves the post on the
        #: board, where the coordinator's next read finds it.
        self.coordinator_mention_hook: Callable[[Post], None] | None = None

    # -- identity ------------------------------------------------------

    @property
    def title(self) -> str:
        return self.board.title or "untitled swarm"

    @property
    def dir(self) -> Path:
        return self.board.root

    @property
    def head(self) -> int:
        return self.board.head

    def set_title(self, title: str) -> str:
        clean = " ".join((title or "").split())[:80]
        if clean:
            self.board.title = clean
            self.board.save()
        return self.title

    # -- visibility ----------------------------------------------------

    @staticmethod
    def _sees_all(member: Member) -> bool:
        return member.role in SEE_ALL_ROLES or member.name == mn.COORDINATOR

    def view_channels(self, member: Member) -> set[str]:
        """``main`` plus the member's subscriptions (everything for seeing roles)."""
        if self._sees_all(member):
            return {MAIN, *self.board.channels}
        return {MAIN, *member.channels}

    def _visible(self, member: Member, post: Post) -> bool:
        return post.channel == MAIN or post.channel in self.view_channels(member)

    # -- board ---------------------------------------------------------

    async def post(self, agent: str, text: str, channel: str | None = None) -> Post:
        """Append a post and wake whoever it names."""
        body = (text or "").strip()
        if not body:
            raise SwarmError('board{action:"post"} needs text.')
        if MAIN in mn.channel_calls(body):
            raise SwarmError("`@#main` is `@all`: use @all to wake everybody.")
        member = self._member(agent)
        where = self._post_channel(member, channel)
        async with self._lock:
            post = self.board.append(member.name, body, where)
        self._dispatch(post)
        return post

    def _post_channel(self, member: Member, channel: str | None) -> str:
        if channel is None or not str(channel).strip():
            # A worker's posts go to its first channel, where its brief landed.
            if member.name != mn.COORDINATOR and member.channels:
                return member.channels[0]
            return MAIN
        clean = str(channel).strip().lower().lstrip("#")
        if clean == "*":
            raise SwarmError('board{action:"post"} goes to one channel; `*` is for reading.')
        found = self.board.channel(clean)
        if found is None:
            raise SwarmError(
                f"No channel #{clean}. Channels: {', '.join('#' + c for c in self.board.channels)}"
            )
        if found.archived:
            raise SwarmError(f"#{clean} is archived: no more posts there, history stays readable.")
        return clean

    def _dispatch(self, post: Post) -> None:
        for member in [self.coordinator, *self.members.values()]:
            if member.row.killed:
                continue
            if not self._wakes(member, post):
                continue
            member.wake.set()
            # Naming it, not merely being seen by it: a member that last waited
            # with ``mentions_only: false`` should not have every status post
            # interrupt the turn it is writing.
            if member.parked or not self._wakes(member, post, mentions_only=True):
                continue
            if member.name == mn.COORDINATOR:
                # No parked ``board.wait`` to hand it back through: a coordinator
                # writing a reply or running another tool only learns of the post
                # if the host injects it into the turn that is already running.
                self._hand_to_coordinator(post)
            else:
                self._hand_to_worker(member, post)

    def _hand_to_coordinator(self, post: Post) -> None:
        """Give a busy coordinator's live turn the post its mention woke it for."""
        hook = self.coordinator_mention_hook
        if hook is None:
            return
        try:
            hook(post)
        except Exception:
            log.exception("coordinator mention hook failed")

    def _hand_to_worker(self, member: Member, post: Post) -> None:
        """Inject a post into a worker's turn while that turn is still running.

        A worker in its first turn is being briefed from the same text the
        ``add`` post carries, so it is left alone. The read cursor is left alone
        too: the post may still be in the agent's injection queue when its turn
        ends, and a wake prompt that skips it would lose it altogether -- a
        repeat here is the cheaper mistake.
        """
        if member.turns == 0:
            return
        agent = member.agent
        interject = getattr(agent, "interject", None)
        if not callable(interject):
            return
        try:
            interject(format_mention(post))
        except Exception:
            log.exception("swarm mention injection failed for @%s", member.name)

    def woken_by(self, post: Post) -> list[str]:
        """Who a just-posted message wakes, for the tool's one-line summary."""
        return [
            member.name
            for member in [self.coordinator, *self.members.values()]
            if not member.row.killed and self._wakes(member, post)
        ]

    def _wakes(self, member: Member, post: Post, mentions_only: bool | None = None) -> bool:
        """Whether ``post`` should wake ``member``.

        ``@name`` crosses channels: naming a worker is a doorbell wherever the
        post is. ``@#channel`` calls everyone who follows that channel.
        """
        if member.name == post.agent:
            return False
        if mn.addressed(post.text, member.name):
            return True
        called = mn.channel_calls(post.text)
        if called and (self._sees_all(member) or self.view_channels(member) & called):
            return True
        mode_any = member.row.wait_mode == "any" if mentions_only is None else not mentions_only
        return mode_any and self._visible(member, post)

    def read(
        self, member_name: str, since: int = 0, limit: int = 50, channel: str | None = None
    ) -> str:
        member = self._member(member_name)
        wanted = (channel or "").strip().lstrip("#")
        if wanted == "*":
            channels: set[str] | None = None
            where = "every channel"
        elif wanted:
            found = self.board.channel(wanted)
            if found is None:
                raise SwarmError(
                    f"No channel #{wanted}. Channels: "
                    + ", ".join("#" + c for c in [MAIN, *self.board.channels])
                )
            channels = {wanted}
            where = f"#{wanted}"
        else:
            channels = None if self._sees_all(member) else self.view_channels(member)
            where = "your channels"
        posts = self.board.since(since, limit=limit, channels=channels)
        if posts:
            member.row.last_read_seq = posts[-1].seq
            self._save_row(member)
        header = f"board {self.title!r} · head #{self.head} · {where}"
        if len(posts) == limit:
            header += f" · newest {limit} after #{since}"
        return render_posts(posts, header=header)

    async def wait(
        self, member_name: str, since: int = 0, mentions_only: bool = True, timeout: float = 0.0
    ) -> str:
        """Park ``member`` until a post it cares about arrives; return it."""
        member = self._member(member_name)
        member.row.wait_mode = "mentions" if mentions_only else "any"
        deadline = time.monotonic() + timeout if timeout > 0 else 0.0
        while True:
            posts = self._unseen(member, since, mentions_only)
            if posts:
                return self._deliver(member, posts)
            if member.row.killed or member.cancel.is_set():
                raise SwarmError(f"{member.name} was stopped.")
            if not self._others_alive(member):
                return (
                    "Nobody else is running in this swarm, so no post can wake you. "
                    "Do the work, then post and end your turn."
                )
            if self._nobody_left(member):
                return (
                    "Every other member is parked or stopped and no post is pending, so "
                    "nobody is coming. Finish up: post your status with @coordinator and "
                    "end your turn."
                )
            member.state = WAITING
            member.parked = True
            self._save_row(member)
            member.wake.clear()
            # A post can land between the check and the clear; re-check to avoid
            # sleeping through it.
            posts = self._unseen(member, since, mentions_only)
            if posts:
                member.parked = False
                return self._deliver(member, posts)
            try:
                if deadline:
                    remaining = max(0.0, deadline - time.monotonic())
                    await asyncio.wait_for(member.wake.wait(), remaining)
                else:
                    await member.wake.wait()
            except TimeoutError:
                member.parked = False
                member.state = WORKING
                self._save_row(member)
                return (
                    f"Waited {timeout:.0f}s and nothing woke you. "
                    f'Read the board with board{{action:"read", since:{since}}} and decide.'
                )
            finally:
                member.parked = False
            if member.row.killed or member.cancel.is_set():
                raise SwarmError(f"{member.name} was stopped.")
            member.state = WORKING
            self._save_row(member)

    def _unseen(self, member: Member, since: int, mentions_only: bool) -> list[Post]:
        visible = self.view_channels(member)
        return [
            post
            for post in self.board.since(since)
            if (post.channel in visible or post.channel == MAIN)
            and self._wakes(member, post, mentions_only=mentions_only)
        ]

    def _deliver(self, member: Member, posts: list[Post]) -> str:
        member.row.last_read_seq = posts[-1].seq
        member.state = WORKING
        self._save_row(member)
        return render_posts(posts, header=f"board woke @{member.name} · head #{self.head}")

    def _others_alive(self, member: Member) -> bool:
        """Whether anybody but ``member`` can still post to the board."""
        if member.name != mn.COORDINATOR:
            # The coordinator is always there to brief a worker, even between
            # its own turns.
            return True
        return any(m.alive for m in self.members.values())

    def _nobody_left(self, member: Member) -> bool:
        """True when every other live member is parked or stopped (a stall)."""
        others = [m for m in self.members.values() if m.name != member.name and m.alive]
        if any(not (m.parked or m.state in (STOPPED, WAITING)) for m in others):
            return False
        if member.name != mn.COORDINATOR:
            return self.coordinator.parked
        return bool(others)

    # -- channels ------------------------------------------------------

    def channel_action(
        self,
        op: str,
        channel: str = "",
        topic: str = "",
        name: str = "",
        actor: str = mn.COORDINATOR,
    ) -> str:
        """``create`` | ``list`` | ``subscribe`` | ``unsubscribe`` | ``archive``."""
        clean = (channel or "").strip().lower().lstrip("#")
        action = (op or "").strip().lower()
        me = self._member(actor)
        if action == "list":
            return self._channel_list()
        if not clean:
            raise SwarmError(f"channel {action} needs a channel name.")
        if action == "create":
            if clean == MAIN:
                raise SwarmError("#main already exists and everyone is in it.")
            if clean in self.board.channels:
                raise SwarmError(f"#{clean} already exists.")
            if not _valid_channel(clean):
                raise SwarmError(
                    f"{clean!r} is not a channel name: lowercase letters, digits, - and _."
                )
            created = self.board.create_channel(clean, topic, actor)
            return f"Created #{created.name}" + (f": {created.topic}" if created.topic else "")
        found = self.board.channel(clean)
        if found is None or clean == MAIN:
            raise SwarmError(
                f'No channel #{clean}. Create it with channel{{op:"create", channel:"{clean}"}}.'
            )
        if action == "archive":
            if me.name != mn.COORDINATOR and found.created_by != me.name:
                raise SwarmError(f"Only the coordinator or #{clean}'s creator can archive it.")
            found.archived = True
            self.board.channels[clean] = found
            self.board.save_channels()
            return f"Archived #{clean}. History stays readable; no more posts."
        if action in ("subscribe", "unsubscribe"):
            target = self._member(name) if name else me
            if me.name != mn.COORDINATOR and target.name not in (me.name, *self._helpers_of(me)):
                raise SwarmError(f"@{me.name} can only move itself or the helpers it added.")
            if action == "subscribe":
                if clean not in target.row.channels:
                    target.row.channels.append(clean)
            else:
                target.row.channels = [c for c in target.row.channels if c != clean]
            self._save_row(target)
            where = ", ".join("#" + c for c in target.row.channels) or "(main only)"
            return f"@{target.name} now follows {where}."
        raise SwarmError(
            f"Unknown channel op {op!r}: use create, list, subscribe, unsubscribe, archive."
        )

    def _channel_list(self) -> str:
        channels = self.board.channels
        lines = [f'channels · swarm "{self.title}"']
        followers: dict[str, list[str]] = {MAIN: ["everyone"]}
        for member in [self.coordinator, *self.members.values()]:
            for chan in member.row.channels:
                followers.setdefault(chan, []).append(member.name)
        for name in [MAIN, *channels]:
            if name == MAIN:
                lines.append(f"  #{name:<14} {followers.get(name, ['everyone'])[0]:<12} {''}")
                continue
            spec = channels[name]
            who = followers.get(name) or []
            topic = spec.topic or "(no topic)"
            mark = " [archived]" if spec.archived else ""
            lines.append(
                f"  #{name:<14} {len(who)} follower(s){mark}  {topic}"
                + (f" · {', '.join('@' + w for w in who)}" if who else "")
            )
        if not channels:
            lines.append("  (no channels yet — the board is all in #main)")
        return "\n".join(lines)

    # -- members -------------------------------------------------------

    def _member(self, name: str) -> Member:
        clean = (name or "").strip().lower().lstrip("@")
        if clean in ("", mn.COORDINATOR):
            return self.coordinator
        member = self.members.get(clean)
        if member is None:
            row = self.board.rows.get(clean)
            if row is None:
                raise SwarmError(
                    f"No member {clean!r}. Members: " + (", ".join(self._names()) or "(none)")
                )
            # A roster row from a previous process: known, but not running.
            member = Member(name=clean, role=row.role, row=row)
        return member

    def _names(self) -> list[str]:
        return [m.name for m in self.members.values() if not m.row.killed]

    def _helpers_of(self, member: Member) -> list[str]:
        return [
            m.name for m in self.members.values() if m.added_by == member.name and not m.row.killed
        ]

    def _save_row(self, member: Member) -> None:
        if member.name != mn.COORDINATOR:
            member.row.state = member.state
            with contextlib.suppress(Exception):
                self.board.upsert(member.row)
        self._check_all_idle()

    def set_all_idle_callback(self, callback: Callable[[], None] | None) -> None:
        """Notify the host once when every live worker is waiting or stopped."""
        self._all_idle_callback = callback
        self._check_all_idle()

    def _check_all_idle(self) -> None:
        workers = [member for member in self.members.values() if not member.row.killed]
        all_idle = bool(workers) and all(member.state in (WAITING, STOPPED) for member in workers)
        if not all_idle:
            self._all_idle_notified = False
            return
        # Wake a coordinator parked in board.wait: nobody is coming, so the wait
        # must return now instead of trapping the main agent. It is not in
        # ``self.members`` -- that holds the spawned workers only.
        coord = self.coordinator
        if coord.parked:
            coord.wake.set()
        if self._all_idle_notified or self._all_idle_callback is None:
            return
        self._all_idle_notified = True
        try:
            self._all_idle_callback()
        except Exception:
            log.exception("all-idle callback failed")

    def _free_name(self, wanted: str) -> str:
        base = _clean_name(wanted)
        names = {m.name for m in self.members.values()} | set(self.board.rows)
        if base not in names and base not in (mn.ALL, mn.COORDINATOR):
            return base
        for i in range(2, 100):
            candidate = f"{base}-{i}"
            if candidate not in names:
                return candidate
        raise SwarmError(f"No free name left for {wanted!r}.")

    async def add(
        self,
        name: str,
        brief: str,
        *,
        model: str | None = None,
        role: str = "worker",
        tasks: list[str] | None = None,
        n: int | None = None,
        channels: list[str] | None = None,
        workspace: str = "inherit",
        fork: str = "",
        added_by: str = mn.COORDINATOR,
    ) -> list[str]:
        """Spawn one member, or ``<name>-1..k`` when ``tasks``/``n`` ask for a group."""
        if self._closed:
            raise SwarmError("This swarm is closed.")
        actor = self._member(added_by)
        live = len([m for m in self.members.values() if m.alive])
        wanted = max(1, len(tasks or []), int(n or 1))
        if live + wanted > MAX_MEMBERS:
            raise SwarmError(
                f"A swarm holds {MAX_MEMBERS} live members and {live} are running. "
                f"Kill finished workers before adding {wanted} more."
            )
        brief = (brief or "").strip()
        if not brief:
            raise SwarmError("add needs a brief: the worker starts fresh and sees only that.")
        if _clean_name(name) in (mn.ALL, mn.COORDINATOR):
            raise SwarmError(f"{name!r} is a reserved roster name; pick another.")
        if workspace not in WORKSPACES:
            raise SwarmError(
                f"workspace must be one of {', '.join(WORKSPACES)} (got {workspace!r})."
            )
        subs = [c.strip().lstrip("#").lower() for c in (channels or []) if c and c.strip()]
        if not subs and actor.name != mn.COORDINATOR:
            # A helper joins its adder's areas unless told otherwise.
            subs = list(actor.row.channels)
        for chan in subs:
            found = self.board.channel(chan)
            if found is None:
                raise SwarmError(
                    f"No channel #{chan}. Create it first: "
                    f'channel{{op:"create", channel:"{chan}"}}.'
                )
        fork_from = (fork or "").strip().lstrip("@").lower()
        if fork_from:
            if fork_from != mn.COORDINATOR:
                self._member(fork_from)  # raises when the name is unknown
            if actor.name != mn.COORDINATOR and fork_from not in (
                actor.name,
                *self._helpers_of(actor),
            ):
                raise SwarmError(f"@{actor.name} can only fork from itself or its own helpers.")
        elif actor.name != mn.COORDINATOR and not self._sees_all(actor):
            # A worker forking nothing starts fresh, which is fine.
            pass

        slices = list(tasks or [])
        spawns: list[SpawnRequest] = []
        for index in range(wanted):
            slice_name = f"{_clean_name(name)}-{index + 1}" if wanted > 1 else name
            member_name = self._free_name(slice_name)
            piece = brief
            if slices:
                piece = f"{brief}\n\nYour slice: {slices[index]}"
            spawns.append(
                SpawnRequest(
                    name=member_name,
                    role=role,
                    brief=piece,
                    model=(model or "").strip(),
                    channels=subs,
                    workspace=workspace,
                    fork=fork_from,
                    added_by=actor.name,
                )
            )

        for spawn in spawns:
            await self._start(spawn)

        names = [s.name for s in spawns]
        says = ", ".join(f"@{n}" for n in names)
        where = subs[0] if subs else MAIN
        await self.post(actor.name, f"{says} {brief}", where)
        return names

    async def _start(self, spawn: SpawnRequest) -> Member:
        row = MemberRow(
            name=spawn.name,
            role=spawn.role,
            model=spawn.model or str(getattr(self.parent, "model", "") or ""),
            state=WORKING,
            wait_mode="mentions",
            channels=list(spawn.channels),
            workspace=spawn.workspace,
            added_by=spawn.added_by,
        )
        member = Member(
            name=spawn.name,
            role=spawn.role,
            brief=spawn.brief,
            model=row.model or "",
            row=row,
            state=WORKING,
            started_at=time.time(),
            fork_from=spawn.fork,
            cwd=str(getattr(self.parent, "cwd", "") or ""),
        )
        if spawn.workspace != "inherit" and spawn.role not in ("verifier", "reader"):
            await self._make_workspace(member)
        member.task = asyncio.create_task(self._member_loop(member), name=f"swarm-{spawn.name}")
        self.members[spawn.name] = member
        self.board.upsert(row)
        self._check_all_idle()
        return member

    async def kill(self, name: str, actor: str = mn.COORDINATOR) -> str:
        clean = (name or "").strip().lower().lstrip("@")
        if clean in ("", mn.COORDINATOR):
            raise SwarmError("The coordinator cannot kill itself.")
        me = self._member(actor)
        member = self.members.get(clean)
        if member is None:
            row = self.board.rows.get(clean)
            if row is None:
                raise SwarmError(f"No member {clean!r}.")
            if me.name != mn.COORDINATOR and row.added_by != me.name:
                raise SwarmError(f"@{me.name} can only kill helpers it added.")
            row.killed = True
            row.state = KILLED
            self.board.upsert(row)
            return f"@{clean} was already gone; marked killed."
        if me.name != mn.COORDINATOR and member.added_by != me.name:
            raise SwarmError(f"@{me.name} can only kill helpers it added.")
        member.row.killed = True
        member.state = KILLED
        member.cancel.set()
        member.wake.set()
        self._save_row(member)
        if member.task is not None and not member.task.done():
            member.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await member.task
        await self._clean_workspace(member)
        left = self._helpers_of(member)
        note = f" Its helpers survive: {', '.join('@' + n for n in left)}." if left else ""
        return (
            f"Killed @{clean}. It cannot be revived; add a fresh worker if the work is "
            f"unfinished.{note}"
        )

    async def close(self) -> None:
        self._closed = True
        for member in list(self.members.values()):
            member.row.killed = True
            member.cancel.set()
            member.wake.set()
            if member.task is not None and not member.task.done():
                member.task.cancel()
        for member in list(self.members.values()):
            if member.task is not None:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await member.task

    def status(self) -> str:
        rows: list[tuple[str, MemberRow, Member | None]] = [
            (m.name, m.row, m) for m in self.members.values() if not m.row.killed
        ]
        for name, row in self.board.rows.items():
            if name not in self.members and not row.killed:
                rows.append((name, row, None))
        lines = [
            f'swarm "{self.title}" · {len(rows)} member(s) · head #{self.head}',
            f"board: {self.board.board_path}",
        ]
        channels = [MAIN, *self.board.channels]
        lines.append("channels: " + " ".join(f"#{c}" for c in channels))
        if not rows:
            lines.append("  (no workers yet — add sends one off)")
        for name, row, member in rows:
            state = member.state if member is not None else row.state
            role = "" if row.role in ("worker", "") else f"[{row.role}] "
            bits = [f"  @{name:<14} {state:<8} {role}"]
            if row.model:
                bits.append(row.model)
            bits.append(f"read #{row.last_read_seq}")
            if row.channels:
                bits.append(" ".join("#" + c for c in row.channels))
            if row.workspace != "inherit":
                bits.append(f"workspace:{row.workspace}")
            if row.added_by not in ("", mn.COORDINATOR):
                bits.append(f"added by @{row.added_by}")
            if member is not None and member.error:
                bits.append(f"error: {member.error[:60]}")
            if member is not None and member.pending_model:
                bits.append(f"→ {member.pending_model} next turn")
            lines.append("  ".join(bits))
        waiting = [
            m.name for m in self.members.values() if not m.row.killed and m.state == WAITING
        ]
        if waiting:
            lines.append("waiting: " + ", ".join(f"@{n}" for n in waiting))
        return "\n".join(lines)

    # -- models --------------------------------------------------------

    def models(self, all_models: bool = False) -> str:
        """What `add{model}` accepts: the catalog, plus what this swarm runs."""
        lines = [f"current model: {getattr(self.parent, 'model', '') or '(unknown)'}"]
        running = sorted({m.model for m in self.members.values() if m.model and not m.row.killed})
        if running:
            lines.append("in this swarm: " + ", ".join(running))
        try:
            from ctx.ai.models import get_all_models

            catalog = get_all_models(enrich=False)
        except Exception as exc:  # noqa: BLE001
            lines.append(f"(model catalog unavailable: {exc})")
            return "\n".join(lines)
        ids = sorted({getattr(m, "id", "") for m in catalog if getattr(m, "id", "")})
        limit = None if all_models else 40
        shown = ids if limit is None else ids[:limit]
        page = "" if limit is None else f", first {len(shown)}"
        lines.append(f"{len(ids)} model(s) available{page}")
        lines.extend(f"  {name}" for name in shown)
        if limit is not None and len(ids) > limit:
            lines.append("  … pass all:true for the whole list")
        return "\n".join(lines)

    def switch_model(self, name: str, model: str, actor: str = mn.COORDINATOR) -> str:
        """Queue a model switch; it lands at the member's next turn."""
        clean_model = (model or "").strip()
        if not clean_model:
            raise SwarmError("model needs a model name (see models).")
        me = self._member(actor)
        member = self._member(name) if name else me
        if member.name == mn.COORDINATOR:
            raise SwarmError(
                "Switch the conversation's own model with /model, not the swarm tool."
            )
        if me.name != mn.COORDINATOR and member.name != me.name and member.added_by != me.name:
            raise SwarmError(f"@{me.name} can only switch itself or helpers it added.")
        if member.row.killed:
            raise SwarmError(f"@{member.name} is killed; nothing to switch.")
        member.pending_model = clean_model
        member.wake.set()
        when = "at its next turn" if member.state == WORKING or member.parked else "now"
        return (
            f"@{member.name} switches to {clean_model} {when}; it keeps its conversation "
            f"and picks up where it left off."
        )


__all__ = [
    "MAX_ACTIVITY",
    "MAX_MEMBERS",
    "MAX_TURNS",
    "SEE_ALL_ROLES",
    "WORKER_PROMPT",
    "WORKSPACES",
    "ActivityEvent",
    "Member",
    "SpawnRequest",
    "SwarmEngine",
    "SwarmError",
    "close_all_engines",
    "current_engine",
    "default_swarm_dir",
    "engine_for",
    "forget_engine",
    "peek_engine",
    "resolve_api_and_base_url",
    "worker_tools",
]
