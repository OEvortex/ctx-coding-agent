"""The ``run_python`` trace, composed instead of printed.

A run is a cell, not a paragraph: the program is a band, guest output nests under it,
tool calls are annotations with right-aligned costs, and the text the model reads is a
pinned block at the foot — reserved before anything else is laid out, so it is on screen
in every frame that has one.

The shell page draws the roster and the frame; this module draws one job's inside, and
falls back to a plain tail for a real command (whose output has no structure).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ctx.term import ansi
from ctx.term import theme as _theme

#: The program band never eats more than this share of the box, and never fewer than this
#: many lines: the events below it are the point once the program is known.
CODE_SHARE = 45
CODE_SHARE_WITH_RESULT = 30
CODE_MIN = 3
#: The result block is pinned at the foot and capped: it is a value, not a log.
RESULT_MAX = 8
#: Guest output keeps at most this share of the page before it starts scrolling.
OUT_SHARE = 45

RULE = "─"
_NAMES = re.compile(r"(\d+) names?\b")
_REASON = re.compile(r"\s*(✋|✗|KeyboardInterrupt)")


@dataclass(slots=True)
class TraceView:
    """One job's trace, already sorted into the parts the layout treats differently."""

    cell: str = ""
    label: str = ""
    code: list[str] = field(default_factory=list)
    events: list[tuple[str, str]] = field(default_factory=list)
    result: list[str] = field(default_factory=list)
    status: str = ""


def split(trace: tuple[tuple[str, str], ...] | list[tuple[str, str]]) -> TraceView:
    """Sort a typed trace into the program, the events, and the result."""
    view = TraceView()
    for kind, text in trace:
        if kind == "meta":
            view.cell, view.label = _meta(text)
        elif kind == "code":
            view.code.append(text)
        elif kind == "result":
            view.result.append(text)
        elif kind == "status":
            view.status = text
        else:
            view.events.append((kind, text))
    return view


def names_in(trace: tuple[tuple[str, str], ...] | list[tuple[str, str]]) -> int:
    """How many names the namespace held, as the run's last line reports it."""
    for kind, text in reversed(trace):
        if kind == "status":
            found = _NAMES.search(text)
            if found:
                return int(found.group(1))
    return 0


class _Derived:
    """The parts of one trace the renderer reuses between frames.

    A run's trace grows line by line and is redrawn every frame; re-sorting
    and re-spacing the whole history per frame made a large run quadratic.
    The cache keeps the parsed view and the spaced events, extending them in
    place when the same list has grown, so a frame costs the window it shows.
    """

    __slots__ = ("length", "source", "spaced", "statuses", "view")

    def __init__(self, source: tuple | list) -> None:
        self.source = source
        self.length = 0
        self.view = TraceView()
        self.spaced: list[tuple[str, str]] = []
        self.statuses: list[str] = []

    def extend(self, trace: tuple | list) -> None:
        start = self.length
        for kind, text in trace[start:]:
            if kind == "meta":
                self.view.cell, self.view.label = _meta(text)
            elif kind == "code":
                self.view.code.append(text)
            elif kind == "result":
                self.view.result.append(text)
            elif kind == "status":
                self.view.status = text
                self.statuses.append(text)
            else:
                self.view.events.append((kind, text))
                if kind == "call" and self.spaced and self.spaced[-1][0] not in ("call", "ret"):
                    self.spaced.append(("blank", ""))
                self.spaced.append((kind, text))
        self.length = len(trace)

    def names(self) -> int:
        for text in reversed(self.statuses):
            found = _NAMES.search(text)
            if found:
                return int(found.group(1))
        return 0


_DERIVED: dict[int, _Derived] = {}


def _derived(trace: tuple[tuple[str, str], ...] | list[tuple[str, str]]) -> _Derived:
    key = id(trace)
    entry = _DERIVED.get(key)
    if entry is not None and entry.source is trace and len(trace) >= entry.length:
        if len(trace) != entry.length:
            entry.extend(trace)
        return entry
    entry = _Derived(trace)
    entry.extend(trace)
    if len(_DERIVED) >= 4:
        del _DERIVED[next(iter(_DERIVED))]
    _DERIVED[key] = entry
    return entry


def _meta(text: str) -> tuple[str, str]:
    """``▸ c2 · count defs per file · 12 lines`` -> ("c2", "count defs per file")."""
    body = text.lstrip("▸ ").strip()
    parts = [part.strip() for part in body.split("·")]
    cell = parts[0] if parts and parts[0].startswith("c") else ""
    label = parts[1] if len(parts) > 1 else ""
    return cell, label


def render(
    trace: tuple[tuple[str, str], ...] | list[tuple[str, str]],
    *,
    width: int,
    height: int,
    elapsed: float = 0.0,
    names: int = 0,
    status: str = "running",
    follow: bool = True,
    scroll: int = 0,
) -> list[str]:
    """Draw one trace into exactly ``height`` rows of at most ``width`` cells."""
    if width < 12 or height < 3:
        return [ansi.clip(" " * width, width) for _ in range(max(0, height))]
    cached = _derived(trace)
    view = cached.view
    rows: list[str] = [_head(view, status, elapsed, names, width)]
    body = _body(view, cached.spaced, width, height - 1, status, follow, scroll)
    rows.extend(body)
    while len(rows) < height:
        rows.append(" " * width)
    return [ansi.pad(ansi.clip(row, width), width) for row in rows[:height]]


# -- the head ---------------------------------------------------------------


def _head(view: TraceView, status: str, elapsed: float, names: int, width: int) -> str:
    t = _theme.current()
    name = f"{t.swarm.accent}{ansi.BOLD}{view.cell or 'run'}{ansi.RESET}"
    label = f"{t.statusline_style} · {view.label}{ansi.RESET}" if view.label else ""
    left = f"{name}{label}"
    face, style = _face(status)
    clock = f"{elapsed:.1f}s" if elapsed else ""
    right = " · ".join(part for part in (f"{names} names" if names else "", clock, face) if part)
    right = f"{style}{right}{ansi.RESET}"
    gap = width - ansi.width(left) - ansi.width(right)
    if gap < 1:
        return ansi.clip(left + " " + right, width)
    return left + " " * gap + right


def _face(status: str) -> tuple[str, str]:
    t = _theme.current()
    if status == "running":
        return "◈ running", t.tag_style
    if status == "stopped":
        return "■ stopped", t.red_style
    if status == "failed":
        return "✕ failed", t.red_style
    return "✓ done", t.dim_style


# -- the body ---------------------------------------------------------------


def _body(
    view: TraceView,
    spaced: list[tuple[str, str]],
    width: int,
    height: int,
    status: str,
    follow: bool,
    scroll: int,
) -> list[str]:
    """Program band, then events, then the pinned result — in the room that is left."""
    if height <= 0:
        return []
    t = _theme.current()
    room = height
    pinned: list[str] = []
    has_result = bool(view.result) and status != "running"
    if has_result:
        # The result is what the user opened this for, so it is reserved before anything
        # else -- but only for the rows it needs, never a fixed share.
        wanted = min(len(view.result) + 1, RESULT_MAX)
        pinned = _result_block(view.result, width, min(wanted, max(3, height * 40 // 100)))
        room -= len(pinned)
    # The head already says done/failed and the clock; the foot is for the *reason*.
    reason = bool(_REASON.match(view.status or ""))
    status_row = _status_row(view.status, width) if reason and status != "running" else ""
    if status_row:
        room -= 1

    code_room = 0
    if view.code:
        share = CODE_SHARE_WITH_RESULT if has_result else CODE_SHARE
        code_room = max(CODE_MIN, min(len(view.code) + 1, room * share // 100))
        code_room = min(code_room, max(0, room - 1))
    events_room = max(0, room - code_room)

    rows: list[str] = []
    if code_room:
        rows.extend(_code_band(view.code, width, code_room))
    rows.extend(_events(spaced if view.events else [], width, events_room, follow, scroll, status))
    rows.extend(pinned)
    if status_row:
        rows.append(status_row)
    # Anything that did not fit is said out loud rather than silently dropped.
    while len(rows) < height and rows and rows[-1].strip() == "":
        rows.pop()
    if len(rows) < height:
        rows.extend([" " * width] * (height - len(rows)))
    if len(rows) > height:
        rows = rows[:height]
    if not rows:
        rows = [f"{t.dim_style}{'':<{width}}{ansi.RESET}"]
    return rows


def _code_band(code: list[str], width: int, height: int) -> list[str]:
    """The program on a tinted band with a rule down its left edge."""
    t = _theme.current()
    rule = f"{t.swarm.accent}▌{ansi.RESET}"
    number_w = max(2, len(str(len(code))))
    rows: list[str] = []
    shown = code[: max(0, height - 1)]
    for number, line in enumerate(shown, 1):
        gutter = f"{t.diff_gutter_style}{number:>{number_w}}{ansi.RESET}"
        rows.append(
            f"{rule} {gutter} {t.dim_style}│{ansi.RESET} {t.tool_stdout_style}{line}{ansi.RESET}"
        )
    if len(code) > len(shown):
        rest = len(code) - len(shown)
        rows.append(f"{rule} {t.dim_style}{'':>{number_w}} │  … {rest} more lines{ansi.RESET}")
    while len(rows) < height:
        rows.append(f"{rule}{' ' * max(0, width - 1)}")
    return rows


def _events(
    spaced: list[tuple[str, str]],
    width: int,
    height: int,
    follow: bool,
    scroll: int,
    status: str = "running",
) -> list[str]:
    """Output and tool traffic, tailing while the run is live."""
    if height <= 0 or not spaced:
        return []
    t = _theme.current()
    # The events arrive with a call's leading air already inserted by the
    # cache. Window them first: a live run shows its newest, a finished one
    # reads from its first event, and a scroll pins the window.
    window = spaced
    marker = ""
    if len(window) > height:
        if not follow:
            start = max(0, min(scroll, len(window) - height))
            window = window[start : start + height]
        elif status == "running":
            dropped = len(window) - height + 1
            window = window[-(height - 1) :]
            marker = f"{t.dim_style}  … {dropped} earlier lines{ansi.RESET}"
        else:
            dropped = len(window) - height + 1
            window = window[: height - 1]
            marker = f"{t.dim_style}  … {dropped} later lines{ansi.RESET}"
    rendered = [_event_line(kind, text, width) for kind, text in window]
    rendered = [
        row if kind != "blank" else "" for (kind, _text), row in zip(window, rendered, strict=True)
    ]
    return (
        ([marker] if marker and status == "running" else [])
        + rendered
        + ([marker] if marker and status != "running" else [])
    )


def _event_line(kind: str, text: str, width: int) -> str:
    t = _theme.current()
    if kind == "out":
        body = ansi.ellipsis(text, max(1, width - 5))
        return f"   {t.dim_style}│{ansi.RESET} {t.statusline_style}{body}{ansi.RESET}"
    if kind == "call":
        return f"   {t.tool_stderr_style}{ansi.ellipsis(text, max(1, width - 3))}{ansi.RESET}"
    if kind == "ret":
        # `← read · 104 chars · 250 ms`: the cost right-aligned, so a column of calls can
        # be scanned for the expensive one.
        head, sep, cost = text.partition(" · ")
        left = f"   {t.dim_style}{head}{ansi.RESET}"
        if not sep:
            return left
        right = f"{t.diff_gutter_style}{cost}{ansi.RESET}"
        gap = width - ansi.width(left) - ansi.width(right) - 1
        if gap < 1:
            return ansi.clip(f"   {text}", width)
        return left + " " * gap + right + " "
    return f"   {ansi.ellipsis(text, max(1, width - 3))}"


def _result_block(result: list[str], width: int, room: int) -> list[str]:
    """The text the model reads: a rule, then the value, brighter than anything above."""
    t = _theme.current()
    label = " the result the model reads "
    dash = max(0, width - len(label) - 3)
    head = f"{t.divider_style}{RULE * 2}{label}{RULE * max(0, dash)}{ansi.RESET}"
    rows = [head]
    body = result[: max(0, room - 1)]
    hidden = len(result) - len(body)
    if hidden:
        body = [*body[: max(0, len(body) - 1)], f"… {hidden} more lines"]
    for line in body:
        if line.startswith("… "):
            rows.append(f"   {t.dim_style}{line}{ansi.RESET}")
            continue
        text = ansi.ellipsis(line, max(1, width - 3))
        rows.append(f"{t.swarm.accent}▌{ansi.RESET} {t.statusline_style}{text}{ansi.RESET}")
    return rows


def _status_row(status: str, width: int) -> str:
    t = _theme.current()
    style = t.dim_style if status.startswith("✓") else t.red_style
    return f"{style}{ansi.ellipsis(status, width)}{ansi.RESET}"


__all__ = ["TraceView", "names_in", "render", "split"]
