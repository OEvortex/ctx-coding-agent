"""Pointer decoding and routing: reports, capture, hover, clicks and menus.

This module is the single home for mouse support in `ctx.term`. It owns:

* :class:`MouseEvent` and the SGR/X10/urxvt report decoders;
* pixel-to-cell coordinate conversion for terminals with SGR pixel mode;
* :class:`MouseRouter` / :class:`HitRegion` for overlapping paint-order hit tests;
* :class:`MouseTracker` for capture, drag, hover and click chains;
* :class:`ClickChain`, shared by the decoder and tracker.

All state is plain Python. Feed parsed :class:`MouseEvent` objects (or the
legacy ``"mouse:..."`` strings) into routers and trackers.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable
from dataclasses import dataclass, replace
from enum import StrEnum
from time import monotonic

__all__ = [
    "ClickChain",
    "HitRegion",
    "MouseAction",
    "MouseEvent",
    "MouseRouter",
    "MouseTracker",
    "PointerEvent",
    "PointerKind",
    "mouse_from_sgr",
    "mouse_from_urxvt",
    "mouse_from_x10",
    "parse_mouse",
    "set_mouse_cell_size",
]


class MouseAction(StrEnum):
    """Mouse report actions and buttons."""

    LEFT = "left"
    MIDDLE = "middle"
    RIGHT = "right"
    BACK = "back"
    FORWARD = "forward"
    CLICK = "click"
    RELEASE = "release"
    MOVE = "move"
    HOVER = "hover"
    WHEELUP = "wheelup"
    WHEELDOWN = "wheeldown"
    WHEELLEFT = "wheelleft"
    WHEELRIGHT = "wheelright"


class PointerKind(StrEnum):
    """Kinds of routed pointer events."""

    DOWN = "down"
    DRAG = "drag"
    UP = "up"
    CLICK = "click"
    HOVER = "hover"
    ENTER = "enter"
    LEAVE = "leave"
    WHEEL = "wheel"


PRESSES = frozenset({"left", "middle", "right", "back", "forward"})
#: Default double/triple-click window and movement slop (cells).
CLICK_INTERVAL = 0.5
CLICK_SLOP = 1
_CLICKABLE = frozenset({"left", "middle", "right"})
_WHEELS = ("wheelup", "wheeldown", "wheelleft", "wheelright")
_ACTIONS = PRESSES | {"click", "release", "move", "hover"} | set(_WHEELS)
_BUTTONS = {0: "left", 1: "middle", 2: "right"}
_MODIFIER_BITS = ((4, "shift"), (8, "alt"), (16, "ctrl"))

#: Cell pixel size when SGR pixel coordinates are active: (width, height).
_mouse_cell_size: tuple[int, int] | None = None


def set_mouse_cell_size(size: tuple[int, int] | None) -> None:
    """Set the cell size used to convert SGR pixel coordinates back to cells."""
    global _mouse_cell_size
    if size is not None:
        width, height = int(size[0]), int(size[1])
        _mouse_cell_size = (width, height) if width > 0 and height > 0 else None
    else:
        _mouse_cell_size = None


@dataclass(frozen=True)
class MouseEvent:
    """One decoded mouse report, independent of its wire encoding."""

    action: MouseAction
    x: int
    y: int
    modifiers: frozenset[str] = frozenset()
    clicks: int = 1
    button: str | None = None

    @property
    def col(self) -> int:
        """0-based column."""
        return self.x - 1

    @property
    def row(self) -> int:
        """0-based row."""
        return self.y - 1

    @property
    def name(self) -> str:
        """The legacy string form: ``mouse:<action>:<x>:<y>``."""
        base = self.action
        if self.clicks >= 2:
            base = f"{'double' if self.clicks == 2 else 'triple'}-{base}"
        prefix = [name for name in ("shift", "alt", "ctrl") if name in self.modifiers]
        return f"mouse:{'+'.join([*prefix, base])}:{self.x}:{self.y}"


def parse_mouse(event: str) -> MouseEvent | None:
    """Parse a ``mouse:...`` event string back into :class:`MouseEvent`."""
    parts = event.split(":")
    if len(parts) != 4 or parts[0] != "mouse":
        return None
    try:
        x = int(parts[2])
        y = int(parts[3])
    except ValueError:
        return None
    tokens = parts[1].split("+")
    base = tokens[-1]
    modifiers = tokens[:-1]
    if any(name not in ("shift", "alt", "ctrl") for name in modifiers):
        return None
    clicks = 1
    for prefix, count in (("double-", 2), ("triple-", 3)):
        if base.startswith(prefix) and base[len(prefix) :] in PRESSES:
            clicks, base = count, base[len(prefix) :]
            break
    if base not in _ACTIONS:
        return None
    button = base if base in PRESSES else None
    return MouseEvent(MouseAction(base), x, y, frozenset(modifiers), clicks, button=button)


def _mouse_from_code(
    code: int, x: int, y: int, *, release: bool, cells: bool = True
) -> MouseEvent:
    if cells and _mouse_cell_size is not None:
        width, height = _mouse_cell_size
        x = max(1, (x - 1) // width + 1)
        y = max(1, (y - 1) // height + 1)
    modifiers = frozenset(name for bit, name in _MODIFIER_BITS if code & bit)
    low = code & 3
    button: str | None = None
    if code & 0x80:
        action = (
            MouseAction.BACK
            if low == 0
            else MouseAction.FORWARD
            if low == 1
            else MouseAction.CLICK
        )
        button = action if action in ("back", "forward") else None
    elif code & 0x40:
        action = MouseAction(_WHEELS[low])
    elif code & 0x20:
        if low == 3:
            action = MouseAction.HOVER
        else:
            action = MouseAction.MOVE
            button = _BUTTONS.get(low)
    elif release or low == 3:
        action = MouseAction.RELEASE
        button = _BUTTONS.get(low) if low != 3 else None
    else:
        action = MouseAction(_BUTTONS[low])
        button = action
    return MouseEvent(action, x, y, modifiers, 1, button)


def mouse_from_sgr(seq: str) -> MouseEvent | None:
    """Decode the parameter body of an SGR mouse report (``<b;x;yM``)."""
    if not seq.startswith("<") or not seq.endswith(("M", "m")):
        return None
    fields = seq[1:-1].split(";")
    if len(fields) != 3:
        return None
    try:
        code, x, y = (int(part) for part in fields)
    except ValueError:
        return None
    return _mouse_from_code(code, x, y, release=seq.endswith("m"))


def mouse_from_urxvt(seq: str) -> MouseEvent | None:
    """Decode a urxvt-style ``b;x;yM`` mouse report."""
    if not seq.endswith(("M", "m")):
        return None
    fields = seq[:-1].split(";")
    if len(fields) != 3 or not all(part.isdigit() for part in fields):
        return None
    code, x, y = (int(part) for part in fields)
    return _mouse_from_code(code, x, y, release=seq.endswith("m"))


def mouse_from_x10(raw: bytes) -> MouseEvent | None:
    """Decode the three offset bytes after ``CSI M``."""
    if len(raw) != 3:
        return None
    code, x, y = (value - 32 for value in raw)
    if code < 0 or x < 1 or y < 1:
        return None
    return _mouse_from_code(code, x, y, release=False, cells=False)


class ClickChain:
    """Track repeated presses into a double/triple-click count."""

    def __init__(
        self, *, interval: float = 0.5, slop: int = 1, clock: Callable[[], float] | None = None
    ) -> None:
        self.interval = interval
        self.slop = slop
        self._clock = clock or monotonic
        self._last: tuple[str, Hashable | None, int, int, float, int] | None = None

    def reset(self) -> None:
        self._last = None

    def count(self, action: str, x: int, y: int, target: Hashable | None = None) -> int:
        """Record a press and return its run length (1, 2 or 3)."""
        now = self._clock()
        last = self._last
        count = 1
        if (
            last is not None
            and last[0] == action
            and last[1] == target
            and abs(last[2] - x) <= self.slop
            and abs(last[3] - y) <= self.slop
            and now - last[4] <= self.interval
        ):
            count = min(3, last[5] + 1)
        self._last = (action, target, x, y, now, count)
        return count

    def track(self, event: MouseEvent) -> MouseEvent:
        """Return ``event`` with its click chain filled in for presses."""
        if event.action not in PRESSES:
            return event
        count = self.count(event.action, event.x, event.y)
        return event if count == 1 else replace(event, clicks=count)


@dataclass(frozen=True)
class PointerEvent:
    """One routed pointer event.

    ``kind`` is one of ``down``, ``drag``, ``up``, ``click``, ``hover``,
    ``enter``, ``leave`` or ``wheel``. ``target`` is the host's hit-test
    result (or the captured target for a drag); ``chain`` is the click count
    on ``click`` events; ``button`` is the press button when known.
    """

    kind: PointerKind
    target: Hashable | None
    event: MouseEvent
    chain: int = 1
    button: str | None = None


MouseHandler = Callable[[MouseEvent], object]


@dataclass(frozen=True)
class HitRegion:
    """A rectangular pointer target in 0-based terminal cells."""

    col: int
    row: int
    width: int
    height: int
    handler: MouseHandler
    name: str = ""

    def contains(self, col: int, row: int) -> bool:
        return self.col <= col < self.col + self.width and self.row <= row < self.row + self.height


class MouseRouter:
    """Paint-order hit routing for overlapping widgets.

    The host clears and registers regions while painting a frame. A pointer
    report is offered to the topmost region containing it (last registered wins);
    a handler that returns a falsy value lets the event fall through to regions
    underneath.
    """

    def __init__(self) -> None:
        self._regions: list[HitRegion] = []

    def clear(self) -> None:
        self._regions.clear()

    def add(
        self, col: int, row: int, width: int, height: int, handler: MouseHandler, *, name: str = ""
    ) -> HitRegion:
        if width <= 0 or height <= 0:
            return HitRegion(col, row, 0, 0, handler, name)
        region = HitRegion(col, row, width, height, handler, name)
        self._regions.append(region)
        return region

    @property
    def regions(self) -> tuple[HitRegion, ...]:
        return tuple(self._regions)

    def hit(self, col: int, row: int) -> HitRegion | None:
        for region in reversed(self._regions):
            if region.contains(col, row):
                return region
        return None

    def dispatch(self, event: MouseEvent | str) -> object | None:
        parsed = parse_mouse(event) if isinstance(event, str) else event
        if parsed is None:
            return None
        col, row = parsed.col, parsed.row
        for region in reversed(self._regions):
            if not region.contains(col, row):
                continue
            result = region.handler(parsed)
            if result:
                return result
        return None


class MouseTracker:
    """Turn raw mouse reports plus hit-tested targets into pointer events."""

    def __init__(
        self,
        *,
        click_interval: float = CLICK_INTERVAL,
        click_slop: int = CLICK_SLOP,
        drag_threshold: int = 1,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.click_interval = click_interval
        self.click_slop = click_slop
        self.drag_threshold = max(0, int(drag_threshold))
        self._clock = clock or monotonic
        self._clicks = ClickChain(interval=click_interval, slop=click_slop, clock=self._clock)
        self._hover: Hashable | None = None
        self._captured: Hashable | None = None
        self._captured_button: str | None = None
        self._press_at = (0, 0)
        self._press_event: MouseEvent | None = None
        self._dragging = False

    @property
    def captured(self) -> Hashable | None:
        """The target currently receiving a drag, if any."""
        return self._captured

    @property
    def hovered(self) -> Hashable | None:
        """The target the pointer is currently over."""
        return self._hover

    def reset(self) -> None:
        self._hover = None
        self._captured = None
        self._captured_button = None
        self._press_event = None
        self._dragging = False
        self._clicks.reset()

    def handle(
        self, event: MouseEvent | str, target: Hashable | None = None
    ) -> list[PointerEvent]:
        parsed = parse_mouse(event) if isinstance(event, str) else event
        if parsed is None:
            return []
        if parsed.action in PRESSES:
            return self._press(parsed, target)
        if parsed.action in ("move", "hover"):
            return self._move(parsed, target)
        if parsed.action == "release":
            return self._release(parsed, target)
        if parsed.action.startswith("wheel"):
            return [PointerEvent(PointerKind.WHEEL, target, parsed)]
        return []

    # -- internals ---------------------------------------------------------

    def _press(self, event: MouseEvent, target: Hashable | None) -> list[PointerEvent]:
        self._captured = target
        self._captured_button = event.action
        self._press_at = (event.x, event.y)
        self._press_event = event
        self._dragging = False
        events = self._hover_transition(event, target)
        events.append(PointerEvent(PointerKind.DOWN, target, event, button=event.action))
        return events

    def _move(self, event: MouseEvent, target: Hashable | None) -> list[PointerEvent]:
        if self._captured is not None:
            dx = abs(event.x - self._press_at[0])
            dy = abs(event.y - self._press_at[1])
            if not self._dragging and max(dx, dy) >= self.drag_threshold:
                self._dragging = True
            if self._dragging:
                return [
                    PointerEvent(
                        PointerKind.DRAG, self._captured, event, button=self._captured_button
                    )
                ]
            return []
        events = self._hover_transition(event, target)
        events.append(PointerEvent(PointerKind.HOVER, target, event))
        return events

    def _release(self, event: MouseEvent, target: Hashable | None) -> list[PointerEvent]:
        captured = self._captured
        press = self._press_event
        was_drag = self._dragging
        button = event.button or self._captured_button
        self._captured = None
        self._captured_button = None
        self._press_event = None
        self._dragging = False
        routed = captured if captured is not None else target
        events = [PointerEvent(PointerKind.UP, routed, event, button=button)]
        if (
            not was_drag
            and press is not None
            and press.action in _CLICKABLE
            and routed is not None
        ):
            chain = self._clicks.count(press.action, press.x, press.y, routed)
            events.append(
                PointerEvent(PointerKind.CLICK, routed, press, chain=chain, button=press.action)
            )
        self._hover = target
        return events

    def _hover_transition(self, event: MouseEvent, target: Hashable | None) -> list[PointerEvent]:
        if target == self._hover:
            return []
        events: list[PointerEvent] = []
        if self._hover is not None:
            events.append(PointerEvent(PointerKind.LEAVE, self._hover, event))
        if target is not None:
            events.append(PointerEvent(PointerKind.ENTER, target, event))
        self._hover = target
        return events
