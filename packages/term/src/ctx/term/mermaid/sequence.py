"""Mermaid sequence diagrams as text.

Supported: participants/actors (with ``as`` aliases), messages with solid or
dashed arrows (``->>``, ``-->>``, ``->``, ``-->``, ``-x``, ``--x``), self
messages, ``Note over/left of/right of`` and ``autonumber``. Block keywords
(``alt``/``loop``/``opt``/``end``) are accepted and ignored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ctx.term import ansi

from .flowchart import _clean
from .grid import Grid

_HEADER_RE = re.compile(r"^\s*sequenceDiagram\b")
_PARTICIPANT_RE = re.compile(r"^\s*(?:participant|actor)\s+(\S+)(?:\s+as\s+(.+))?$")
_NOTE_RE = re.compile(
    r"^\s*Note\s+(?P<pos>left of|right of|over)\s+(?P<who>[^:]+):\s*(?P<text>.*)$", re.IGNORECASE
)
_MSG_RE = re.compile(
    r"^\s*(?P<src>[\w.]+)\s*"
    r"(?P<arrow>-->>|->>|-->|->|--x|-x|--\)|-\))\s*"
    r"[+-]?(?P<dst>[\w.]+)\s*(?::\s*(?P<label>.*))?$"
)
_IGNORED = re.compile(
    r"^\s*(?:activate\b|deactivate\b|loop\b|alt\b|else\b|opt\b|end\b|par\b|and\b|"
    r"rect\b|critical\b|break\b|box\b|title\b|link\b|links\b|properties\b|details\b|"
    r"create\b|destroy\b)"
)


@dataclass
class Participant:
    id: str
    label: str
    x: int = 0
    w: int = 0

    @property
    def center(self) -> int:
        return self.x + self.w // 2


@dataclass
class Event:
    kind: str  # "msg" or "note"
    src: str = ""
    dst: str = ""
    label: str = ""
    dashed: bool = False
    head: str = "arrow"
    pos: str = "over"
    who: list[str] = field(default_factory=list)


@dataclass
class _Parsed:
    participants: list[Participant]
    events: list[Event]
    autonumber: bool


def _arrow_spec(arrow: str) -> tuple[bool, str]:
    dashed = arrow.startswith("--")
    if arrow.endswith("x"):
        return dashed, "cross"
    if arrow.endswith(")"):
        return dashed, "circle"
    if arrow.endswith(">>"):
        return dashed, "arrow"
    return dashed, "none"


def parse(source: str) -> _Parsed | None:
    lines = source.splitlines()
    started = False
    participants: dict[str, Participant] = {}
    order: list[str] = []
    events: list[Event] = []
    autonumber = False

    def touch(pid: str) -> None:
        if pid not in participants:
            participants[pid] = Participant(pid, pid)
            order.append(pid)

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("%%"):
            continue
        if not started:
            if not _HEADER_RE.match(line):
                return None
            started = True
            continue
        if line.startswith("autonumber"):
            autonumber = True
            continue
        m = _MSG_RE.match(line)
        if m:
            src, dst = m.group("src"), m.group("dst")
            touch(src)
            touch(dst)
            dashed, head = _arrow_spec(m.group("arrow"))
            label = _clean(m.group("label") or "")
            events.append(Event("msg", src=src, dst=dst, label=label, dashed=dashed, head=head))
            continue
        if _IGNORED.match(line):
            continue
        m = _PARTICIPANT_RE.match(line)
        if m:
            pid = m.group(1)
            label = _clean(m.group(2)) if m.group(2) else pid
            if pid in participants:
                participants[pid].label = label
            else:
                participants[pid] = Participant(pid, label)
                order.append(pid)
            continue
        m = _NOTE_RE.match(line)
        if m:
            who = [part.strip() for part in m.group("who").split(",") if part.strip()]
            for pid in who:
                touch(pid)
            events.append(
                Event("note", pos=m.group("pos").lower(), who=who, label=_clean(m.group("text")))
            )
            continue
        m = _MSG_RE.match(line)
        if m:
            src, dst = m.group("src"), m.group("dst")
            touch(src)
            touch(dst)
            dashed, head = _arrow_spec(m.group("arrow"))
            label = _clean(m.group("label") or "")
            events.append(Event("msg", src=src, dst=dst, label=label, dashed=dashed, head=head))
            continue
    if not started or not order:
        return None
    if autonumber:
        number = 0
        for event in events:
            if event.kind == "msg":
                number += 1
                event.label = f"{number}. {event.label}".strip()
    return _Parsed([participants[i] for i in order], events, autonumber)


def _layout_columns(participants: list[Participant], events: list[Event], cols: int) -> None:
    for p in participants:
        p.w = max(3, ansi.width(p.label) + 2)
    count = len(participants)
    gaps = [6] * max(0, count - 1)
    index = {p.id: i for i, p in enumerate(participants)}
    for event in events:
        if event.kind != "msg" or event.src == event.dst:
            continue
        a, b = index[event.src], index[event.dst]
        lo, hi = (a, b) if a < b else (b, a)
        span = sum(gaps[lo:hi])
        want = min(ansi.width(event.label) + 4, 46)
        if want > span:
            deficit = want - span
            add, rem = divmod(deficit, hi - lo)
            for g in range(lo, hi):
                gaps[g] += add + (1 if g - lo < rem else 0)
    budget = max(12, cols)

    def total() -> int:
        return 2 + sum(p.w for p in participants) + sum(gaps) + 2

    while total() > budget and any(g > 3 for g in gaps):
        for g in range(len(gaps)):
            if gaps[g] > 3:
                gaps[g] -= 1
                if total() <= budget:
                    break
    x = 2
    for i, p in enumerate(participants):
        p.x = x
        x += p.w + (gaps[i] if i < len(gaps) else 0)


def _box(grid: Grid, x: int, y: int, label: str, *, width: int | None = None) -> int:
    w = width or max(3, ansi.width(label) + 2)
    grid.put(x, y, "┌")
    grid.put(x + w - 1, y, "┐")
    if w > 2:
        grid.put_run(y, x + 1, x + w - 2, "─")
        grid.put_run(y + 2, x + 1, x + w - 2, "─")
    grid.put(x, y + 2, "└")
    grid.put(x + w - 1, y + 2, "┘")
    grid.put(x, y + 1, "│")
    grid.put(x + w - 1, y + 1, "│")
    pad = max(0, w - 2 - ansi.width(label))
    grid.put_text(x + 1 + pad // 2, y + 1, label)
    return w


def _wrap(label: str, limit: int) -> list[str]:
    if not label:
        return []
    if ansi.width(label) <= limit:
        return [label]
    return ansi.wrap(label, limit)


def render(source: str, cols: int = 80) -> list[str] | None:
    parsed = parse(source)
    if parsed is None:
        return None
    participants, events = parsed.participants, parsed.events
    _layout_columns(participants, events, cols)
    by_id = {p.id: p for p in participants}
    # Plan row positions first so the lifelines know their span.
    placements: list[tuple[Event, int, list[str], int]] = []
    y = 4
    for event in events:
        if event.kind == "msg":
            src, dst = by_id[event.src], by_id[event.dst]
            if event.src == event.dst:
                avail = max(6, cols - src.center - 4)
                lines = _wrap(event.label, avail)
                placements.append((event, y, lines, 2))
                y += max(1, len(lines)) + 2
            else:
                span = max(6, abs(dst.center - src.center) - 2)
                lines = _wrap(event.label, span)
                placements.append((event, y, lines, 1))
                y += len(lines) + 1
        else:
            lines = _wrap(event.label, min(28, max(6, cols - 8))) or [""]
            height = len(lines) + 2
            placements.append((event, y, lines, height))
            y += height
        y += 1
    bottom_y = y
    grid = Grid()
    grid.reserve(cols, bottom_y + 3)
    # lifelines
    for p in participants:
        if bottom_y > 2:
            grid.put_column(p.center, 2, bottom_y - 1, "│")
    # top and bottom participant boxes
    for p in participants:
        _box(grid, p.x, 0, p.label, width=p.w)
        _box(grid, p.x, bottom_y, p.label, width=p.w)
    # events
    for event, top, lines, _height in placements:
        if event.kind == "msg":
            src, dst = by_id[event.src], by_id[event.dst]
            if event.src == event.dst:
                c = src.center
                for k, line in enumerate(lines):
                    grid.put_text(c + 1, top + k, line)
                arrow_row = top + max(1, len(lines))
                grid.put(c + 1, arrow_row, "─")
                grid.put(c + 2, arrow_row, "┐")
                grid.put(c + 1, arrow_row + 1, "◀" if event.head != "none" else "─")
                grid.put(c + 2, arrow_row + 1, "┘")
                continue
            lo, hi = sorted((src.center, dst.center))
            width = max(1, hi - lo)
            for k, line in enumerate(lines):
                start = lo + 1 + max(0, (width - 1 - ansi.width(line)) // 2)
                grid.put_text(start, top + k, line)
            arrow_row = top + len(lines)
            if hi - lo > 1:
                grid.put_run(arrow_row, lo + 1, hi - 1, "┄" if event.dashed else "─")
            head_x = hi - 1 if dst.center > src.center else lo + 1
            if event.head == "arrow":
                grid.put(head_x, arrow_row, "▶" if dst.center > src.center else "◀")
            elif event.head == "cross":
                grid.put(head_x, arrow_row, "✕")
            elif event.head == "circle":
                grid.put(head_x, arrow_row, "○")
            continue
        who = [by_id[pid] for pid in event.who if pid in by_id]
        if not who:
            continue
        text_w = max((ansi.width(line) for line in lines), default=1)
        w = text_w + 4
        if event.pos == "over":
            left = who[0].x if len(who) == 1 else min(p.x for p in who)
            right = who[0].x + who[0].w if len(who) == 1 else max(p.x + p.w for p in who)
            x = left + max(0, (right - left - w) // 2)
        elif event.pos == "right of":
            x = who[0].x + who[0].w + 1
        else:
            x = max(0, who[0].x - w - 1)
        x = max(0, min(x, max(0, cols - w)))
        box_y = top
        grid.put(x, box_y, "┌")
        grid.put(x + w - 1, box_y, "┐")
        grid.put(x, box_y + len(lines) + 1, "└")
        grid.put(x + w - 1, box_y + len(lines) + 1, "┘")
        for cx in range(x + 1, x + w - 1):
            grid.put(cx, box_y, "─")
            grid.put(cx, box_y + len(lines) + 1, "─")
        for k, line in enumerate(lines):
            grid.put(x, box_y + 1 + k, "│")
            grid.put(x + w - 1, box_y + 1 + k, "│")
            pad = max(0, w - 2 - ansi.width(line))
            grid.put_text(x + 1 + pad // 2, box_y + 1 + k, line)
    return grid.render(cols)
