"""Mermaid sequence diagrams as text.

Supported: participants/actors (with ``as`` aliases), messages with solid or
dashed arrows (``->>``, ``-->>``, ``->``, ``-->``, ``-x``, ``--x``, ``-)``,
``--)``), self messages, ``Note over/left of/right of`` and ``autonumber``.
Block keywords (``alt``/``loop``/``opt``/``end``) are accepted and ignored.

The frame is centred in *cols*.  Participants give up label width before gap
width; when even minimal boxes cannot fit, the trailing participants fold into
one ``+N`` column so nothing spills past the frame or vanishes from the
diagram.  Lifelines and message shafts are drawn as connector masks, so a
shaft crossing a lifeline merges into ``┼`` instead of cutting it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from ctx.term import ansi

from .flowchart import _clean
from .grid import Grid, L, R

_HEADER_RE = re.compile(r"^\s*sequenceDiagram\b")
_PARTICIPANT_RE = re.compile(r"^\s*(?:participant|actor)\s+(\S+)(?:\s+as\s+(.+))?$")
_NOTE_RE = re.compile(
    r"^\s*Note\s+(?P<pos>left of|right of|over)\s+(?P<who>[^:]+):\s*(?P<text>.*)$", re.IGNORECASE
)
_MSG_RE = re.compile(
    r"^\s*(?P<src>[\w.]+)\s*"
    r"(?P<arrow>-->>|--x|--\)|-->|->>|-x|-\)|->)\s*"
    r"[+-]?(?P<dst>[\w.]+)?"
    r"\s*(?::\s*(?P<label>.*))?$"
)
_AUTONUMBER_RE = re.compile(r"^\s*autonumber(?:\s+(?P<start>\d+)(?:\s+(?P<step>\d+))?)?\s*$")
_IGNORED = re.compile(
    r"^\s*(?:activate\b|deactivate\b|loop\b|alt\b|else\b|opt\b|end\b|par\b|and\b|"
    r"rect\b|critical\b|break\b|box\b|title\b|link\b|links\b|properties\b|details\b|"
    r"create\b|destroy\b)"
)

_GAP = 6  #: preferred cells between two lifelines
_GAP_MIN = 3  #: ``│─▶│`` still reads as an arrow
_GAP_TIGHT = 2  #: ``│▶│``: last resort before labels are trimmed
_BOX_READABLE = 7  #: a five-glyph name still identifies a participant
_BOX_MIN = 5
_BOX_TIGHT = 4
_TIERS = (
    (_GAP_MIN, None),
    (_GAP_MIN, _BOX_READABLE),
    (_GAP_TIGHT, _BOX_READABLE),
    (_GAP_TIGHT, _BOX_MIN),
    (_GAP_TIGHT, _BOX_TIGHT),
)
_TIERS_READABLE = _TIERS[:3]
_MORE_ID = "\x00more"  #: column that stands in for folded participants
_NOTE_MAX = 30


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


@dataclass
class _Place:
    event: Event
    top: int
    lines: list[str]
    height: int
    x: int = 0
    side: int = 1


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
    started = False
    participants: dict[str, Participant] = {}
    order: list[str] = []
    events: list[Event] = []
    autonumber: tuple[int, int] | None = None

    def touch(pid: str) -> None:
        if pid not in participants:
            participants[pid] = Participant(pid, pid)
            order.append(pid)

    for raw in source.splitlines():
        line = raw.strip()
        if not line or line.startswith("%%"):
            continue
        if not started:
            if not _HEADER_RE.match(line):
                return None
            started = True
            continue
        m = _AUTONUMBER_RE.match(line)
        if m:
            autonumber = (int(m.group("start") or 1), max(1, int(m.group("step") or 1)))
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
            events.append(
                Event("note", pos=m.group("pos").lower(), who=who, label=_clean(m.group("text")))
            )
            continue
        m = _MSG_RE.match(line)
        if m:
            src = m.group("src")
            label = _clean(m.group("label") or "")
            if m.group("dst") is None and not label:
                continue
            dst = m.group("dst") or src
            touch(src)
            touch(dst)
            dashed, head = _arrow_spec(m.group("arrow"))
            events.append(Event("msg", src=src, dst=dst, label=label, dashed=dashed, head=head))
            continue
        if _IGNORED.match(line):
            continue
    if not started:
        return None
    by_label = {p.label.casefold(): p.id for p in participants.values()}

    def resolve(name: str) -> str:
        if name in participants:
            return name
        pid = by_label.get(name.casefold())
        if pid is not None:
            return pid
        touch(name)
        by_label[name.casefold()] = name
        return name

    for event in events:
        if event.kind == "note":
            event.who = list(dict.fromkeys(resolve(name) for name in event.who))
    if not order:
        return None
    if autonumber is not None:
        number, step = autonumber
        for event in events:
            if event.kind == "msg":
                event.label = f"{number}. {event.label}".strip()
                number += step
    return _Parsed([participants[i] for i in order], events, autonumber is not None)


def _layout(
    participants: list[Participant],
    events: list[Event],
    cols: int,
    tiers: tuple[tuple[int, int | None], ...] = _TIERS,
) -> bool:
    """Size and place columns; returns whether the frame fits in *cols*."""
    count = len(participants)
    widths = [max(3, ansi.width(p.label) + 2) for p in participants]
    gaps = [_GAP] * max(0, count - 1)
    index = {p.id: i for i, p in enumerate(participants)}

    for event in events:
        if event.kind != "msg" or event.src == event.dst:
            continue
        a, b = index.get(event.src), index.get(event.dst)
        if a is None or b is None:
            continue
        lo, hi = (a, b) if a < b else (b, a)
        want = min(ansi.width(event.label) + 2, 40)
        span = sum(gaps[lo:hi])
        if want > span:
            share, extra = divmod(want - span, hi - lo)
            for g in range(lo, hi):
                gaps[g] += share + (1 if g - lo < extra else 0)

    def total() -> int:
        return sum(widths) + sum(gaps)

    for gap_floor, box_floor in tiers:
        while total() > cols:
            widest = max(gaps, default=0)
            if gaps and widest > gap_floor:
                gaps[gaps.index(widest)] -= 1
            elif box_floor is not None and max(widths, default=0) > box_floor:
                widths[widths.index(max(widths))] -= 1
            else:
                break
        if total() <= cols:
            break

    x = max(0, (cols - total()) // 2)
    for i, p in enumerate(participants):
        p.w = widths[i]
        p.x = x
        x += widths[i] + (gaps[i] if i < len(gaps) else 0)
    return total() <= cols


def _fold(
    participants: list[Participant], events: list[Event], keep: int
) -> tuple[list[Participant], list[Event]]:
    """Keep the first *keep* participants and fold the rest into one column."""
    hidden = {p.id for p in participants[keep:]}
    trial = [Participant(p.id, p.label) for p in participants[:keep]]
    trial.append(Participant(_MORE_ID, f"+{len(hidden)}"))

    def sub(pid: str) -> str:
        return _MORE_ID if pid in hidden else pid

    mapped: list[Event] = []
    for event in events:
        if event.kind == "msg":
            mapped.append(replace(event, src=sub(event.src), dst=sub(event.dst)))
        else:
            who = list(dict.fromkeys(sub(pid) for pid in event.who))
            mapped.append(replace(event, who=who))
    return trial, mapped


def _fit(
    participants: list[Participant], events: list[Event], cols: int
) -> tuple[list[Participant], list[Event]]:
    for tiers in (_TIERS_READABLE, _TIERS):
        for keep in range(len(participants), 1, -1):
            if keep == len(participants):
                trial = [Participant(p.id, p.label) for p in participants]
                mapped = events
            else:
                trial, mapped = _fold(participants, events, keep)
            if _layout(trial, mapped, cols, tiers):
                return trial, mapped
    _layout(participants, events, cols)
    return participants, events


def _box(grid: Grid, x: int, y: int, label: str, width: int) -> None:
    w = max(3, width)
    grid.put(x, y, "┌")
    grid.put(x + w - 1, y, "┐")
    grid.put(x, y + 2, "└")
    grid.put(x + w - 1, y + 2, "┘")
    grid.put_run(y, x + 1, x + w - 2, "─")
    grid.put_run(y + 2, x + 1, x + w - 2, "─")
    grid.put(x, y + 1, "│")
    grid.put(x + w - 1, y + 1, "│")
    text = ansi.clip_ellipsis(label, w - 2)
    grid.put_text(x + 1 + max(0, (w - 2 - ansi.width(text)) // 2), y + 1, text)


def _wrap(label: str, limit: int) -> list[str]:
    if not label:
        return []
    if ansi.width(label) <= limit:
        return [label]
    return ansi.wrap(label, limit)


def _self_side(p: Participant, cols: int) -> int:
    """Which side of the lifeline a self message loops out to."""
    if p.center + 2 < cols:
        return 1
    return -1 if p.center >= 2 else 1


def _self_label(p: Participant, lifelines: list[int], cols: int) -> tuple[int, int, int]:
    """Label column, wrap width and loop side for a self message."""
    c = p.center
    side = _self_side(p, cols)
    if side > 0:
        return c + 2, max(4, cols - c - 2), side
    left = max((x for x in lifelines if x < c), default=0)
    width = max(4, c - left - 2)
    return max(left + 1, c - 2 - width), width, side


def _note_geometry(event: Event, who: list[Participant], cols: int) -> tuple[int, list[str]]:
    left = min(p.x for p in who)
    right = max(p.x + p.w for p in who)
    lines = _wrap(event.label, max(6, min(_NOTE_MAX, cols - 4))) or [""]
    w = max(ansi.width(line) for line in lines) + 4
    if event.pos == "over":
        x = (left + right - w) // 2
    elif event.pos == "right of":
        x = who[0].x + who[0].w + 1
    else:
        x = who[0].x - w - 1
    return max(0, min(x, cols - w)), lines


def _draw_note(grid: Grid, place: _Place) -> None:
    lines, x, top = place.lines, place.x, place.top
    w = max(ansi.width(line) for line in lines) + 4
    bottom = top + len(lines) + 1
    for y in range(top + 1, bottom):
        grid.put_run(y, x + 1, x + w - 2, " ")
    grid.put(x, top, "┌")
    grid.put(x + w - 1, top, "┐")
    grid.put(x, bottom, "└")
    grid.put(x + w - 1, bottom, "┘")
    grid.put_run(top, x + 1, x + w - 2, "─")
    grid.put_run(bottom, x + 1, x + w - 2, "─")
    for k, line in enumerate(lines):
        y = top + 1 + k
        grid.put(x, y, "│")
        grid.put(x + w - 1, y, "│")
        pad = max(0, (w - 2 - ansi.width(line)) // 2)
        grid.put_text(x + 1 + pad, y, line)


def _draw_message(
    grid: Grid,
    event: Event,
    src: Participant,
    dst: Participant,
    place: _Place,
    lifelines: list[int],
    cols: int,
) -> None:
    lo, hi = sorted((src.center, dst.center))
    block = max((ansi.width(line) for line in place.lines), default=0)
    start = max(0, min((lo + hi - block) // 2, cols - block))
    for k, line in enumerate(place.lines):
        pad = max(0, (block - ansi.width(line)) // 2)
        grid.put_text(start + pad, place.top + k, line)
    shaft = place.top + len(place.lines)
    back = dst.center < src.center
    head_x = lo + 1 if back else hi - 1
    if event.head == "none":
        x0, x1 = lo + 1, hi - 1
    elif back:
        x0, x1 = head_x + 1, hi - 1
    else:
        x0, x1 = lo + 1, head_x - 1
    if x1 >= x0:
        cross = [x for x in lifelines if lo < x < hi]
        grid.put_run(shaft, x0, x1, "┄" if event.dashed else "─")
        if event.dashed:
            for x in cross:
                grid.put(x, shaft, "│")
        else:
            for x in cross:
                grid.put(x, shaft, "┼")
    direction = L if back else R
    if event.head == "arrow":
        grid.arrow(head_x, shaft, direction)
    elif event.head == "cross":
        grid.arrow(head_x, shaft, direction, "✕")
    elif event.head == "circle":
        grid.arrow(head_x, shaft, direction, "○")


def _draw_self(grid: Grid, event: Event, p: Participant, place: _Place, cols: int) -> None:
    for k, line in enumerate(place.lines):
        grid.put_text(place.x, place.top + k, line)
    loop = place.top + len(place.lines)
    c = p.center
    dash = "┄" if event.dashed else "─"
    head = {"arrow": "◀", "cross": "✕", "circle": "○"}.get(event.head, dash)
    if _self_side(p, cols) > 0:
        grid.put(c + 1, loop, dash)
        grid.put(c + 2, loop, "┐")
        grid.put(c + 1, loop + 1, head)
        grid.put(c + 2, loop + 1, "┘")
    else:
        grid.put(c - 1, loop, dash)
        grid.put(c - 2, loop, "┌")
        grid.put(c - 1, loop + 1, {"◀": "▶", "✕": "✕", "○": "○"}.get(head, dash))
        grid.put(c - 2, loop + 1, "└")


def render(source: str, cols: int = 80) -> list[str] | None:
    parsed = parse(source)
    if parsed is None:
        return None
    cols = max(cols, 1)
    participants, events = _fit(parsed.participants, parsed.events, cols)
    by_id = {p.id: p for p in participants}
    lifelines = sorted(p.center for p in participants)

    plans: list[_Place] = []
    y = 4
    for event in events:
        if event.kind == "msg":
            src, dst = by_id.get(event.src), by_id.get(event.dst)
            if src is None or dst is None:
                continue
            if src is dst:
                start, width, side = _self_label(src, lifelines, cols)
                lines = _wrap(event.label, width) or [""]
                place = _Place(event, y, lines, len(lines) + 2, start, side)
            else:
                span = max(4, abs(dst.center - src.center) - 3)
                lines = _wrap(event.label, min(span, max(6, cols - 2)))
                place = _Place(event, y, lines, max(1, len(lines) + 1))
            plans.append(place)
            y += place.height + 1
        else:
            who = [by_id[pid] for pid in event.who if pid in by_id]
            if not who:
                continue
            x, lines = _note_geometry(event, who, cols)
            place = _Place(event, y, lines, len(lines) + 2, x)
            plans.append(place)
            y += place.height + 1
    bottom = y

    grid = Grid()
    grid.reserve(cols, bottom + 3)
    if bottom - 1 >= 3:
        for p in participants:
            grid.vline(p.center, 3, bottom - 1)
            if bottom - 1 == 3:
                grid.put(p.center, 3, "│")
    for p in participants:
        _box(grid, p.x, 0, p.label, p.w)
        _box(grid, p.x, bottom, p.label, p.w)
    for place in plans:
        event = place.event
        if event.kind == "note":
            _draw_note(grid, place)
            continue
        src, dst = by_id[event.src], by_id[event.dst]
        if src is dst:
            _draw_self(grid, event, src, place, cols)
        else:
            _draw_message(grid, event, src, dst, place, lifelines, cols)
    return grid.render(cols)
