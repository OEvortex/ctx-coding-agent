"""SwarmBoard: header, channels, roster, activity column and member panel."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ctx.term import ansi, theme

from .helpers import (
    STATE_WORD,
    STATES,
    _styled,
    duration,
    person_style,
    sparkline,
    spinner,
    state_style,
    tool_glyph,
    tool_style,
)
from .view import Ask, EventView, MemberView, SwarmView

#: Below this a board is a diagram of a board: it says what it needs instead.
MIN_COLS = 52
MIN_ROWS = 10

#: The roster column: wide enough for a name and its numbers, never a third of
#: the room. The activity column is where the words are.
ROSTER_MIN = 28
ROSTER_MAX = 44


@dataclass
class SwarmBoard:
    """Header, channels, roster, activity column, and any member's own panel.

    Every band is budgeted before it is drawn, so a short terminal loses
    activity rows before it loses the roster, and loses both before it loses the
    header. A frame is exactly ``height`` rows of exactly ``width`` cells.
    """

    view: SwarmView = field(default_factory=SwarmView)
    selected: int = 0
    focus: str = "roster"  # roster | feed
    channel: str = "all"
    follow: bool = True
    scroll: int = 0
    open_member: str = ""
    panel: str = "activity"  # activity | board
    help: bool = False
    paused: bool = False
    now: float = 0.0
    seen_head: int = 0
    #: The worker's pending tool call, when one is waiting on a human.
    ask: Ask | None = None
    #: The member list a roster index was built from, and that index: a colour
    #: is a member's roster position, and it used to be recomputed per row.
    _roster_index: tuple[list[MemberView], dict[str, int]] | None = field(
        default=None, repr=False, compare=False
    )

    # -- page --------------------------------------------------------------

    def render(self, width: int, height: int) -> list[str]:
        if width < MIN_COLS or height < MIN_ROWS:
            rows = self._too_small(width, height)
        elif not self.view.exists:
            rows = self._empty(width, height)
        else:
            rows = [self._header(width), self._rule(width), self._strip(width), self._rule(width)]
            band = self._ask_band(width) if self.ask is not None else []
            body_h = max(0, height - len(rows) - 1 - len(band))
            rows.extend(self._body(width, body_h))
            rows.extend(band)
            rows.append(self._footer(width))
        rows = self._fit(rows, height)
        # The key box lands on every page, including "no swarm yet": the keys work
        # there too, and asking what they are should always answer.
        if self.help:
            rows = self._overlay_help(rows, width, height)
        return [ansi.pad(ansi.clip(row, width), width) for row in rows]

    def _too_small(self, width: int, height: int) -> list[str]:
        return self._centred(
            [
                f"{theme.current().swarm.accent}⬡ vx swarm{ansi.RESET}",
                "",
                f"{theme.current().dim_style}this board needs {MIN_COLS}x{MIN_ROWS}{ansi.RESET}",
                f"{theme.current().dim_style}the terminal is "
                f"{max(0, width)}x{max(0, height)}{ansi.RESET}",
            ],
            width,
            height,
        )

    def _empty(self, width: int, height: int) -> list[str]:
        t = theme.current()
        return self._centred(
            [
                f"{t.swarm.accent}⬡{ansi.RESET} {t.swarm.accent}{ansi.BOLD}vx swarm{ansi.RESET}",
                "",
                f"{t.hint_style}no swarm in this conversation{ansi.RESET}",
                "",
                f"{t.dim_style}ask for one in the composer: “swarm this refactor{ansi.RESET}",
                f"{t.dim_style}across three files” — workers show up here as they start."
                f"{ansi.RESET}",
                "",
                f"{t.dim_style}esc or left goes back{ansi.RESET}",
            ],
            width,
            height,
        )

    def _centred(self, lines: list[str], width: int, height: int) -> list[str]:
        top = max(0, (height - len(lines)) // 2)
        out = self._fit([""] * top + lines, height)
        centred = []
        for row in out:
            left = max(0, (width - ansi.width(row)) // 2)
            centred.append(" " * left + row)
        return [ansi.pad(ansi.clip(row, width), width) for row in centred]

    # -- bands -------------------------------------------------------------

    def _header(self, width: int) -> str:
        t = theme.current()
        counts = self.view.counts()
        left = (
            f"{t.swarm.accent}⬡{ansi.RESET} "
            f"{t.swarm.accent}{ansi.BOLD}{self.view.title}{ansi.RESET}"
        )
        head = f"{t.swarm.clock}board #{self.view.head}{ansi.RESET}"
        chips: list[str] = []
        for name, glyph, word in STATES:
            count = counts.get(name, 0)
            if not count:
                continue
            style = state_style(name)
            chips.append(f"{style}{glyph}{ansi.RESET}{t.dim_style} {count} {word}{ansi.RESET}")
        joined = f"{t.dim_style}   {ansi.RESET}".join(chips)
        stamp = (
            f"{t.swarm.clock}{duration(self.view.elapsed)}{ansi.RESET}"
            if self.view.elapsed >= 1
            else ""
        )
        tally = f"{t.dim_style}   {ansi.RESET}".join(part for part in (stamp, joined) if part)
        right = head
        for candidate in (
            f"{tally}   {head}" if tally else "",
            f"{t.dim_style}{len(self.view.members)} agents{ansi.RESET}   {head}",
            head,
        ):
            if candidate and ansi.width(left) + ansi.width(candidate) + 2 <= width:
                right = candidate
                break
        return ansi.clip(ansi.pad(left, max(1, width - ansi.width(right))) + right, width)

    def _rule(self, width: int) -> str:
        t = theme.current()
        return f"{t.divider_style}{ansi.repeat('─', max(0, width))}{ansi.RESET}"

    def _strip(self, width: int) -> str:
        """Channel chips on the left; how busy the room is on the right."""
        t = theme.current()
        parts = [self._channel_chip("all"), self._channel_chip("main")]
        parts.extend(self._channel_chip(name) for name in self.view.channels)
        left = " " + f"{t.dim_style}   {ansi.RESET}".join(parts)

        state = (
            f"{t.swarm.blocked}paused{ansi.RESET}"
            if self.paused
            else (
                f"{t.swarm.working}● live{ansi.RESET}"
                if self.follow
                else f"{t.swarm.waiting}‖ held{ansi.RESET}"
            )
        )
        fresh = 0 if self.follow else max(0, self.view.head - self.seen_head)
        if fresh:
            state += f"{t.swarm.blocked}  ▲ {fresh} new{ansi.RESET}"
        tools = self.view.tool_count
        rate = self.view.rate()
        segments = [state]
        if tools:
            segments.insert(0, f"{t.dim_style}{tools} tools{ansi.RESET}")
        if tools and rate:
            segments.insert(1, f"{t.dim_style}{rate:.1f}/min{ansi.RESET}")
        marks = sparkline(self.view.series(26), 26)
        if marks:
            # Quiet buckets stay grey so the bars that move are the ones you see.
            lit = "".join(
                f"{t.swarm.clock}·" if ch == "·" else f"{t.swarm.working}{ch}" for ch in marks
            )
            segments.insert(0, lit + ansi.RESET)
        right = ""
        for segment in reversed(segments):
            candidate = segment if not right else f"{segment}{t.dim_style}   {ansi.RESET}{right}"
            if ansi.width(left) + ansi.width(candidate) + 1 <= width:
                right = candidate
        row = left
        if right and ansi.width(row) + ansi.width(right) + 1 <= width:
            row = ansi.pad(row, width - ansi.width(right)) + right
        return ansi.clip(row, width)

    def _channel_chip(self, name: str) -> str:
        t = theme.current()
        label = f"#{name}"
        count = 0
        if name not in ("all", "main"):
            count = sum(1 for m in self.view.members if name in m.channels)
        text = f"{label}{f' {count}' if count else ''}"
        if self.channel == name:
            return f"{t.swarm.accent}{ansi.BOLD}{text}{ansi.RESET}"
        return f"{t.dim_style}{text}{ansi.RESET}"

    def _footer(self, width: int) -> str:
        t = theme.current()
        if self.ask is not None:
            keys = "1-3 answer · ↑↓ choose · enter confirm · esc deny"
        elif self.open_member:
            keys = "esc back · ↑↓ member · tab roster · left close"
        elif self.focus == "feed":
            keys = "tab roster · ↑↓ scroll · f follow · v panel · ⏎ member · ? keys"
        else:
            keys = "↑↓ select · ⏎ member · tab feed · v panel · 1-9 channel · ? keys · left close"
        hint = f"{t.dim_style}{ansi.ellipsis(keys, width)}{ansi.RESET}"
        if self.open_member:
            tag = f"{self._person(self.open_member)}viewing @{self.open_member}{ansi.RESET}"
            if ansi.width(tag) + 2 < width:
                return ansi.pad(tag, width - ansi.width(hint)) + hint
        return ansi.pad(hint, width)

    def _person(self, name: str) -> str:
        """A member's colour by roster position: the room reads as a set of people."""
        members = self.view.members
        cached = self._roster_index
        if cached is None or cached[0] is not members:
            index = {member.name: position for position, member in enumerate(members)}
            cached = (members, index)
            self._roster_index = cached
        return person_style(name, cached[1].get(name))

    # -- the body ----------------------------------------------------------

    def _body(self, width: int, height: int) -> list[str]:
        if height <= 0:
            return []
        if width >= 84:
            roster_w = self._roster_width(width)
            feed_w = max(20, width - roster_w - 3)
            left = self._roster(roster_w, height)
            right = self._right(feed_w, height)
            rule = f"{theme.current().divider_style}│{ansi.RESET}"
            return [
                ansi.pad(left[index] if index < len(left) else "", roster_w)
                + f" {rule} "
                + (right[index] if index < len(right) else "")
                for index in range(height)
            ]
        members = len(self.view.members)
        roster_h = min(members * 3, max(2, height // 2))
        compact = roster_h < members * 2
        roster = self._roster(width, roster_h, compact=compact)
        rest = height - len(roster) - (1 if height - len(roster) > 2 else 0)
        rows = list(roster)
        if rest > 0:
            rows.append(self._rule(width))
        rows.extend(self._right(width, max(0, rest)))
        return rows[:height]

    def _right(self, width: int, height: int) -> list[str]:
        if self.open_member:
            return self._member_panel(self.open_member, width, height)
        return self._activity(width, height)

    # -- needs you ---------------------------------------------------------

    def _ask_band(self, width: int) -> list[str]:
        """The permission request, on the page rather than in the transcript.

        A worker waiting for a human is the one thing on a live board that cannot
        wait, so it gets the last rows above the keys and the keys themselves.
        """
        ask = self.ask
        if ask is None:
            return []
        t = theme.current()
        name = ask.member
        who = self._person(name)
        rows = [
            self._rule(width),
            ansi.clip(
                f" {t.swarm.blocked}◆{ansi.RESET} {who}{ansi.BOLD}@{name}{ansi.RESET}"
                f"{t.hint_style} wants to run "
                f"{tool_style(ask.label)}{ansi.BOLD}{ask.label}{ansi.DIM_OFF}{ansi.RESET}",
                width,
            ),
            ansi.clip(f" {t.dim_style}$ {ask.target_line(width - 4)}{ansi.RESET}", width),
        ]
        chips: list[str] = []
        for index, option in enumerate(ask.options):
            label = f"{index + 1} {option}"
            if index == ask.selected:
                chips.append(f"{t.swarm.accent}{ansi.BOLD}▸ {label}{ansi.RESET}")
            else:
                chips.append(f"{t.dim_style}  {label}{ansi.RESET}")
        line = " " + f"{t.dim_style}   {ansi.RESET}".join(chips)
        rows.append(ansi.clip(line, width))
        return rows

    # -- roster ------------------------------------------------------------

    def _roster(self, width: int, height: int, *, compact: bool = False) -> list[str]:
        t = theme.current()
        members = self.view.ordered()
        if not members:
            return [f"{t.dim_style}  no workers yet{ansi.RESET}"]
        grouped = not compact and height >= len(members) * 3 + 4
        lines: list[str] = []
        last_state = ""
        for position, member in enumerate(members):
            card = self._card(member, width, position == self.selected, compact=compact)
            addition: list[str] = []
            opens_group = grouped and member.state != last_state
            if opens_group:
                if lines:
                    addition.append("")
                addition.append(self._group_head(member.state, members))
            elif lines and not compact:
                addition.append("")
            addition.extend(card)
            if len(lines) + len(addition) > height:
                remaining = len(members) - position
                marker = f"{t.dim_style}  +{remaining} more…{ansi.RESET}"
                if height - len(lines) >= 1:
                    lines.append(marker)
                elif len(lines) > 1:
                    lines[-1] = marker
                break
            lines.extend(addition)
            if opens_group:
                last_state = member.state
        return lines[:height]

    def _group_head(self, state: str, members: list[MemberView]) -> str:
        count = sum(1 for member in members if member.state == state)
        word = STATE_WORD.get(state, state)
        return f"{state_style(state)}{word.upper()} {count}{ansi.RESET}"

    def _card(self, member: MemberView, width: int, chosen: bool, *, compact: bool) -> list[str]:
        t = theme.current()
        indent = "  " * self._depth(member)
        glyph, style = self._state_face(member)
        bar = f"{t.swarm.accent}▌{ansi.RESET}" if chosen else " "
        lead = f"{bar}{indent}"
        person = self._person(member.name)
        name_style = f"{person}{ansi.BOLD}" if chosen else (person or t.hint_style)
        name = f"{name_style}{member.name}{ansi.RESET}"
        if member.role not in ("worker", "") and member.role != member.name:
            name += f"{t.dim_style} · {member.role}{ansi.RESET}"
        numbers = self._numbers(member)
        room = width - ansi.width(lead) - 3 - ansi.width(numbers) - 1
        first = f"{lead} {style}{glyph}{ansi.RESET} "
        first += ansi.ellipsis(name, max(4, room))
        first = ansi.pad(first, max(1, width - ansi.width(numbers))) + numbers
        if compact:
            room_now = width - ansi.width(first) - 3
            if room_now >= 12:
                return [
                    ansi.clip(
                        f"{first}{t.dim_style} · "
                        f"{ansi.ellipsis(member.activity, room_now)}{ansi.RESET}",
                        width,
                    )
                ]
            return [ansi.clip(first, width)]
        pad = f"{bar}{indent}   "
        counters = self._counters(member)
        where = ansi.ellipsis(
            self._where_line(member), max(6, width - ansi.width(pad) - ansi.width(counters) - 1)
        )
        second = ansi.pad(
            f"{pad}{t.dim_style}{where}{ansi.RESET}", max(1, width - ansi.width(counters))
        )
        second += counters
        third = f"{pad}{self._now_line(member, max(8, width - ansi.width(pad)))}"
        return [ansi.clip(first, width), ansi.clip(second, width), ansi.clip(third, width)]

    def _numbers(self, member: MemberView) -> str:
        """Age and turns, right aligned: the two numbers a watcher skims for."""
        t = theme.current()
        unread = "" if member.state == "killed" else self.view.unread(member)
        tail = (
            f"{t.swarm.accent}+{unread}{ansi.RESET}" if unread else f"{t.swarm.clock}·{ansi.RESET}"
        )
        return f"{t.dim_style}{member.age}m {member.turns}t{ansi.RESET} {tail}"

    def _counters(self, member: MemberView) -> str:
        """How much work this member has actually done."""
        t = theme.current()
        if member.state == "killed":
            return f"{t.dim_style}✕{ansi.RESET} "
        out = f"{t.dim_style}{member.tools}⌁{ansi.RESET}"
        if member.fails:
            out += f"{t.swarm.fail} {member.fails}✗{ansi.RESET}"
        return f"{out} "

    def _now_line(self, member: MemberView, width: int) -> str:
        """The one line that answers "what is it doing": the tool it is running."""
        t = theme.current()
        running = member.running
        activity = member.activity or "—"
        if member.state in ("waiting", "stopped", "killed"):
            return f"{t.dim_style}{ansi.ellipsis(activity, max(4, width))}{ansi.RESET}"
        if member.state == "blocked":
            blocked = t.swarm.blocked
            return f"{blocked}{ansi.ellipsis(activity, max(4, width))}{ansi.RESET}"
        if running is None:
            return f"{t.statusline_style}{ansi.ellipsis(activity, max(4, width))}{ansi.RESET}"
        head = f"{t.swarm.working}{spinner(self.now)}{ansi.RESET} "
        tail = duration(running.secs)
        room = max(4, width - ansi.width(head) - ansi.width(tail) - 1)
        label = ansi.ellipsis(running.label or "tool", 12)
        lead = f"{tool_style(running.label)}{tool_glyph(running.label)}{ansi.RESET} "
        lead += f"{t.hint_style}{label}{ansi.RESET} "
        rest = max(0, room - ansi.width(lead))
        body = lead + f"{t.statusline_style}{ansi.ellipsis(running.detail, rest)}{ansi.RESET}"
        row = f"{head}{body}"
        if tail and ansi.width(row) + ansi.width(tail) + 1 <= width:
            row = ansi.pad(row, width - ansi.width(tail)) + f"{t.swarm.clock}{tail}{ansi.RESET}"
        return row

    def _where_line(self, member: MemberView) -> str:
        bits = [member.model or "—"]
        if member.channels:
            bits.append(" ".join("#" + c for c in member.channels))
        elif member.role in ("narrator", "monitor"):
            bits.append("all channels")
        if member.workspace != "inherit":
            bits.append(member.workspace)
        return " · ".join(bits)

    def _depth(self, member: MemberView) -> int:
        depth = 0
        parent = member.added_by
        seen = {member.name}
        while parent and parent != "coordinator" and parent not in seen:
            upstream = self.view.member(parent)
            if upstream is None:
                break
            depth += 1
            seen.add(parent)
            parent = upstream.added_by
        return depth

    def _state_face(self, member: MemberView) -> tuple[str, str]:
        if member.state == "working":
            frames = ("◇", "◈", "◆", "◈")
            pulse = frames[0 if theme.reduced_motion() else int(self.now * 3) % 4]
            return pulse, state_style("working")
        glyphs = {"blocked": "◆", "waiting": "⏸", "stopped": "○", "killed": "✕"}
        return glyphs.get(member.state, "·"), state_style(member.state)

    # -- the activity column -----------------------------------------------

    def shown_events(self) -> list[EventView]:
        """What the activity column lists: tool calls, or only board posts."""
        events = self.view.timeline(self.channel)
        if self.panel == "board":
            return [event for event in events if event.kind == "say"]
        return events

    def _activity(self, width: int, height: int) -> list[str]:
        t = theme.current()
        if height <= 0:
            return []
        events = self.shown_events()
        rows: list[str] = []
        if height >= 3:
            rows.append(self._panel_head(width, len(events)))
            height -= 1
        if not events:
            rows.append(f"{t.dim_style}  nothing has happened yet{ansi.RESET}")
            return rows
        room = max(0, height)
        tail = events if self.follow else events[: max(0, len(events) - self.scroll)]
        shown = tail[-room:] if room else []
        if rows and len(shown) < len(tail):
            rows[-1] = self._panel_head(width, len(events), hidden=len(tail) - len(shown))
        body = [
            self._event_row(event, width, newest=index == len(shown) - 1)
            for index, event in enumerate(shown)
        ]
        pad = max(0, height - len(body))
        return rows + [""] * pad + body

    def _panel_head(self, width: int, count: int, *, hidden: int = 0) -> str:
        t = theme.current()
        label = "ACTIVITY · BOARD" if self.panel == "activity" else "BOARD"
        where = "all channels" if self.channel == "all" else f"#{self.channel}"
        left = (
            f"{t.swarm.accent}▾{ansi.RESET} {t.swarm.accent}{ansi.BOLD}{label}{ansi.DIM_OFF}"
            f"{t.dim_style} · {where}{ansi.RESET}"
        )
        if hidden:
            right = f"{t.dim_style}+{hidden} older{ansi.RESET}"
        elif self.channel != "all" and self.channel in self.view.channels:
            topic = self.view.channels[self.channel]
            right = f"{t.dim_style}{ansi.ellipsis(topic, max(0, width // 2))}{ansi.RESET}"
        else:
            word = "entries" if self.panel == "activity" else "posts"
            right = f"{t.dim_style}{count} {word}{ansi.RESET}"
        if ansi.width(left) + ansi.width(right) + 1 <= width:
            return ansi.pad(left, width - ansi.width(right)) + right
        return ansi.clip(left, width)

    def _event_row(
        self, event: EventView, width: int, *, newest: bool = False, author: bool = True
    ) -> str:
        """One tool call or one post: who, what, how long, how it went."""
        t = theme.current()
        lead = ""
        if width >= 78 and event.clock:
            lead += f"{t.swarm.clock}{event.clock:>8}{ansi.RESET} "
        if author and width >= 64 and event.agent:
            who = ansi.ellipsis("@" + event.agent, 10)
            lead += f"{self._person(event.agent)}{ansi.pad(who, 11)}{ansi.RESET}"
        if event.kind == "say":
            glyph, label = "▤", "board"
            glyph_style = t.swarm.board
        else:
            glyph = tool_glyph(event.label)
            label = event.label or "tool"
            glyph_style = tool_style(event.label)
        lead += (
            f"{glyph_style}{glyph}{ansi.RESET} "
            f"{t.hint_style}{ansi.pad(ansi.ellipsis(label, 7), 7)}{ansi.RESET}"
        )
        tail = ""
        if event.kind == "say":
            if event.seq:
                tail = f"{t.swarm.clock}#{event.seq}{ansi.RESET}"
        else:
            if event.running:
                mark = f"{t.swarm.accent}{spinner(self.now)}{ansi.RESET}"
                took = f"{t.swarm.accent}{duration(event.secs):>5}{ansi.RESET}"
            elif event.status == "fail":
                mark = f"{t.swarm.fail}✗{ansi.RESET}"
                took = f"{t.swarm.fail}{duration(event.secs):>5}{ansi.RESET}"
            else:
                mark = f"{t.swarm.ok}✓{ansi.RESET}"
                took = f"{t.dim_style}{duration(event.secs):>5}{ansi.RESET}"
            tail = f"{took} {mark}"
        lead_w = ansi.width(lead)
        tail_w = ansi.width(tail) if tail else 0
        room = max(4, width - lead_w - tail_w - 1)
        text = _styled(event.detail) if event.kind == "say" else event.detail
        body_style = t.hint_style if newest else t.statusline_style
        clipped = ansi.ellipsis(text, room)
        row = f"{lead}{body_style}{clipped}{ansi.RESET}"
        if tail and lead_w + ansi.width(clipped) + tail_w + 1 <= width:
            row = ansi.pad(row, width - tail_w) + tail
            return row
        return ansi.clip(row, width)

    # -- one member's panel ------------------------------------------------

    def _member_panel(self, name: str, width: int, height: int) -> list[str]:
        t = theme.current()
        member = self.view.member(name)
        if member is None:
            return [f"{t.dim_style}  no member {name!r}{ansi.RESET}"]
        glyph, style = self._state_face(member)
        unread = self.view.unread(member)
        head = (
            f"{t.swarm.accent}▾{ansi.RESET} {t.swarm.accent}{ansi.BOLD}MEMBER"
            f"{ansi.DIM_OFF}{ansi.RESET}"
        )
        where = " ".join("#" + c for c in member.channels) or "#main"
        if member.workspace != "inherit":
            where += f" · {member.workspace}"
        if ansi.width(head) + ansi.width(where) + 2 <= width:
            head = ansi.pad(head, width - ansi.width(where)) + f"{t.dim_style}{where}{ansi.RESET}"
        role = (
            ""
            if member.role in ("worker", "") or member.role == member.name
            else f"{t.dim_style} · {member.role}{ansi.RESET}"
        )
        rows = [
            ansi.clip(head, width),
            f" {style}{glyph}{ansi.RESET} {self._person(member.name)}{ansi.BOLD}"
            f"{member.name}{ansi.RESET}{role}",
            f"{t.dim_style}{ansi.repeat('─', max(0, width - 1))}{ansi.RESET}",
        ]
        meta = f" {t.hint_style}{member.model or '—'}{ansi.RESET}"
        meta += (
            f"{t.dim_style} · {member.age}m · {member.turns} turns"
            f" · {member.tools} tools"
            f" · read #{member.last_read}{ansi.RESET}"
        )
        if member.fails:
            meta += f"{t.swarm.fail} · {member.fails} failed{ansi.RESET}"
        if unread:
            meta += f"{t.swarm.accent} · +{unread} unread{ansi.RESET}"
        rows.append(ansi.clip(meta, width))
        now = self._now_line(member, max(8, width - 6))
        rows.append(ansi.clip(f" {t.swarm.accent}NOW{ansi.RESET}  {now}", width))
        rows.append("")

        events = [event for event in member.events]
        posts = self.view.posts_by(member.name)
        room = max(0, height - len(rows) - 3)
        shown_events = events[-max(1, room * 3 // 5) :] if room else []
        shown_posts = posts[-max(0, room - len(shown_events) - 1) :] if room else []
        rows.append(f" {t.swarm.accent}ACTIVITY{ansi.RESET}")
        # One member's panel: the author column would repeat the same name on
        # every row, so it goes and the detail gets the room instead.
        rows.extend(self._event_row(event, width, author=False) for event in shown_events)
        if not shown_events:
            rows.append(f" {t.dim_style}no tool calls yet{ansi.RESET}")
        rows.append("")
        rows.append(f" {t.swarm.accent}POSTS ({len(posts)}){ansi.RESET}")
        for post in shown_posts:
            seq = f"{t.dim_style}#{post.seq:<3}{ansi.RESET}"
            area = ""
            if post.channel != "main" and width >= 78:
                area = f"{t.dim_style}{ansi.pad('#' + post.channel, 8)}{ansi.RESET}"
            when = f"{t.dim_style}{post.at:>8}{ansi.RESET} " if post.at and width >= 78 else ""
            room_text = max(6, width - ansi.width(seq) - ansi.width(area) - ansi.width(when) - 2)
            rows.append(
                ansi.clip(
                    f" {when}{seq} {area}{t.statusline_style}"
                    f"{ansi.ellipsis(_styled(post.text), room_text)}{ansi.RESET}",
                    width,
                )
            )
        if not posts:
            rows.append(f" {t.dim_style}nothing yet{ansi.RESET}")
        return rows[:height]

    # -- keys --------------------------------------------------------------

    def key(self, name: str) -> str:
        """Handle one key. Returns ``"close"``, ``"redraw"``, an ask answer, or
        ``"ignore"``. An answer is ``"approve"``, ``"allow"`` or ``"deny"``, and
        only means something while :attr:`ask` is set."""
        if self.ask is not None:
            return self._ask_key(name)
        ordered = self.view.ordered()
        if name in ("left", "esc", "q"):
            if self.open_member:
                self.open_member = ""
                return "redraw"
            if self.help:
                self.help = False
                return "redraw"
            return "close"
        if name == "?":
            self.help = not self.help
            return "redraw"
        if name == "tab":
            self.focus = "feed" if self.focus == "roster" else "roster"
            return "redraw"
        if name == "v":
            self.panel = "board" if self.panel == "activity" else "activity"
            return "redraw"
        if name in ("up", "down", "k", "j"):
            delta = -1 if name in ("up", "k") else 1
            if self.focus == "roster" or self.open_member:
                if ordered:
                    self.selected = max(0, min(len(ordered) - 1, self.selected + delta))
            elif delta < 0:
                self.follow = False
                self.scroll = min(max(0, len(self.shown_events()) - 1), self.scroll + 1)
            else:
                self.scroll = max(0, self.scroll - 1)
            return "redraw"
        if name in ("enter", "o"):
            if ordered:
                member = ordered[min(self.selected, len(ordered) - 1)]
                self.open_member = "" if self.open_member == member.name else member.name
                self.focus = "roster"
            return "redraw"
        if name == "f":
            self.follow = not self.follow
            if self.follow:
                self.scroll = 0
            return "redraw"
        if name in (" ", "space"):
            self.paused = not self.paused
            return "redraw"
        if name.isdigit() and name != "0":
            channels = ["all", "main", *self.view.channels]
            index = int(name)
            if 1 <= index <= len(channels):
                self.channel = channels[index - 1]
            return "redraw"
        return "ignore"

    def _ask_key(self, name: str) -> str:
        ask = self.ask
        if ask is None:
            return "ignore"
        if name in ("up", "k"):
            ask.selected = (ask.selected - 1) % 3
            return "redraw"
        if name in ("down", "j", "tab"):
            ask.selected = (ask.selected + 1) % 3
            return "redraw"
        if name in ("1", "2", "3"):
            ask.selected = int(name) - 1
            return ask.choice
        if name == "enter":
            # Space does not answer: it is the pause key next to the confirm
            # key, and an approval is the one thing on this page that must not
            # be one keystroke away from a reflex.
            return ask.choice
        if name in ("esc", "left", "n"):
            return "deny"
        return "redraw"  # nothing else is live while a worker waits on you

    # -- mouse: GUI-style clicking --------------------------------------

    def _roster_width(self, cols: int) -> int:
        return max(ROSTER_MIN, min(ROSTER_MAX, cols * 36 // 100))

    def handle_mouse(self, event: str, frame: list[str], cols: int) -> str | None:
        """A click or wheel notch. Returns ``approve``/``allow``/``deny`` when a
        click answers a pending :class:`Ask`, else ``None``.

        ``frame`` is the last rendered board (see :meth:`render`); hit-testing
        reads it back with ANSI stripped. Wheel notches move the selection or
        scroll the feed, exactly like ``up``/``down``. On a click, a member name
        (bare or ``@name``, anywhere) selects it, any line of a member's card
        selects it, a ``#channel`` chip switches channel, a pending-ask chip
        answers, and clicking a column focuses it.
        """
        parts = event.split(":")
        action = parts[1] if len(parts) > 1 else ""
        action = action.rsplit("+", 1)[-1]
        if action.startswith(("double-", "triple-")):
            action = action.split("-", 1)[1]
        if action in ("wheelup", "wheeldown"):
            self.key("up" if action == "wheelup" else "down")
            return None
        if action not in ("left", "click") or len(parts) < 4:
            return None
        try:
            x, y = int(parts[2]), int(parts[3])
        except ValueError:
            return None
        if not frame or not (1 <= y <= len(frame)):
            return None
        from .mouse import _ask_click, _channel_at, _member_for_row, _name_token_at, _select_member

        row_text = ansi.strip_ansi(frame[y - 1])
        ordered = self.view.ordered()

        if self.ask is not None:
            return _ask_click(self, frame, x, y)

        if y - 1 == 2:  # the channel strip row
            channel = _channel_at(row_text, x - 1)
            if channel is not None:
                self.channel = channel
                return None

        named = _name_token_at(row_text, x, ordered)
        if named is not None:
            _select_member(self, named)
            return None

        roster_w = self._roster_width(cols)
        if cols >= 84 and x <= roster_w:
            member = _member_for_row(frame, ordered, roster_w, y - 1)
            if member is not None:
                _select_member(self, member)
                return None
            self.focus = "roster"
            return None

        self.focus = "feed"
        return None

    def _overlay_help(self, rows: list[str], width: int, height: int) -> list[str]:
        t = theme.current()
        lines = [
            f"{t.tag_style}{ansi.BOLD}keys{ansi.RESET}",
            "",
            f"{t.hint_style}↑ ↓{ansi.RESET}   move the selection",
            f"{t.hint_style}⏎{ansi.RESET}     open the member's panel",
            f"{t.hint_style}esc{ansi.RESET}   back, then close the board",
            f"{t.hint_style}tab{ansi.RESET}   switch between roster and activity",
            f"{t.hint_style}v{ansi.RESET}     activity timeline or board posts only",
            f"{t.hint_style}1-9{ansi.RESET}   pick a channel",
            f"{t.hint_style}f{ansi.RESET}     follow the tail",
            f"{t.hint_style}space{ansi.RESET} pause the board",
            f"{t.hint_style}left{ansi.RESET}  close",
        ]
        box_w = min(width - 6, max(34, *(ansi.width(line) + 6 for line in lines)))
        box_h = len(lines) + 2
        top = max(0, (height - box_h) // 2)
        left = max(0, (width - box_w) // 2)
        out = list(rows)
        for index in range(box_h):
            if not 0 <= top + index < len(out):
                continue
            if index == 0:
                box = f"{t.divider_style}╭{ansi.repeat('─', box_w - 2)}╮{ansi.RESET}"
            elif index == box_h - 1:
                box = f"{t.divider_style}╰{ansi.repeat('─', box_w - 2)}╯{ansi.RESET}"
            else:
                box = (
                    f"{t.divider_style}│{ansi.RESET} "
                    + ansi.pad(lines[index - 1], box_w - 4)
                    + f" {t.divider_style}│{ansi.RESET}"
                )
            base = ansi.clip(out[top + index], left)
            out[top + index] = ansi.pad(base, left) + box + " " * max(0, width - left - box_w)
        return out

    @staticmethod
    def _fit(rows: list[str], height: int) -> list[str]:
        out = list(rows[:height])
        while len(out) < height:
            out.append("")
        return out


#: A post's doorbell: ``@name``, ``@all`` and ``@#channel``, styled together.
MENTION_RE = re.compile(r"(@#?[A-Za-z0-9][A-Za-z0-9_-]*|@all)")
