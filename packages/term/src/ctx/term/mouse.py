"""Pointer routing: capture, drag detection, hover transitions and click chains.

Hosts own the geometry and hit-testing; this module owns the state rules a
hover/drag/double-click UI needs on top of raw SGR reports:

* a press captures its target, so drags keep reporting to the widget they
  started on even when the pointer moves over another one;
* movement below the drag threshold is not a drag (a click can wobble a cell);
* crossing from one target to another emits ``leave`` then ``enter``;
* presses in the same place within a time window form a double/triple-click
  chain.

All state is plain Python. Feed parsed :class:`~ctx.term.keys.MouseEvent`
objects (or the legacy event strings) together with the target your hit test
resolved for the pointer position.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable
from dataclasses import dataclass
from time import monotonic

from ctx.term.keys import MouseEvent, parse_mouse

__all__ = ["HitRegion", "MouseRouter", "MouseTracker", "PointerEvent"]

_PRESSES = frozenset({"left", "middle", "right", "back", "forward"})
_CLICKABLE = frozenset({"left", "middle", "right"})


@dataclass(frozen=True)
class PointerEvent:
    """One routed pointer event.

    ``kind`` is one of ``down``, ``drag``, ``up``, ``click``, ``hover``,
    ``enter``, ``leave`` or ``wheel``. ``target`` is the host's hit-test
    result (or the captured target for a drag); ``chain`` is the click count
    on ``click`` events; ``button`` is the press button when known.
    """

    kind: str
    target: Hashable | None
    event: MouseEvent
    chain: int = 1
    button: str | None = None


MouseHandler = Callable[[MouseEvent], object]


@dataclass(frozen=True)
class HitRegion:
    """A rectangular pointer target in 0-based terminal cells."""

    x: int
    y: int
    width: int
    height: int
    handler: MouseHandler
    name: str = ""

    def contains(self, col: int, row: int) -> bool:
        return self.x <= col < self.x + self.width and self.y <= row < self.y + self.height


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
        self, x: int, y: int, width: int, height: int, handler: MouseHandler, *, name: str = ""
    ) -> HitRegion:
        if width <= 0 or height <= 0:
            return HitRegion(x, y, 0, 0, handler, name)
        region = HitRegion(x, y, width, height, handler, name)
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
        click_interval: float = 0.5,
        click_slop: int = 1,
        drag_threshold: int = 1,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.click_interval = click_interval
        self.click_slop = click_slop
        self.drag_threshold = max(0, int(drag_threshold))
        self._clock = clock or monotonic
        self._hover: Hashable | None = None
        self._captured: Hashable | None = None
        self._captured_button: str | None = None
        self._press_at = (0, 0)
        self._press_event: MouseEvent | None = None
        self._dragging = False
        self._last_click: tuple[str, Hashable | None, int, int, float, int] | None = None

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
        self._last_click = None

    def handle(
        self, event: MouseEvent | str, target: Hashable | None = None
    ) -> list[PointerEvent]:
        parsed = parse_mouse(event) if isinstance(event, str) else event
        if parsed is None:
            return []
        if parsed.action in _PRESSES:
            return self._press(parsed, target)
        if parsed.action in ("move", "hover"):
            return self._move(parsed, target)
        if parsed.action == "release":
            return self._release(parsed, target)
        if parsed.action.startswith("wheel"):
            return [PointerEvent("wheel", target, parsed)]
        return []

    # -- internals ---------------------------------------------------------

    def _press(self, event: MouseEvent, target: Hashable | None) -> list[PointerEvent]:
        self._captured = target
        self._captured_button = event.action
        self._press_at = (event.x, event.y)
        self._press_event = event
        self._dragging = False
        events = self._hover_transition(event, target)
        events.append(PointerEvent("down", target, event, button=event.action))
        return events

    def _move(self, event: MouseEvent, target: Hashable | None) -> list[PointerEvent]:
        if self._captured is not None:
            dx = abs(event.x - self._press_at[0])
            dy = abs(event.y - self._press_at[1])
            if not self._dragging and max(dx, dy) >= self.drag_threshold:
                self._dragging = True
            if self._dragging:
                return [PointerEvent("drag", self._captured, event, button=self._captured_button)]
            return []
        events = self._hover_transition(event, target)
        events.append(PointerEvent("hover", target, event))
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
        events = [PointerEvent("up", routed, event, button=button)]
        if (
            not was_drag
            and press is not None
            and press.action in _CLICKABLE
            and routed is not None
        ):
            chain = self._count_click(press, routed)
            events.append(PointerEvent("click", routed, press, chain=chain, button=press.action))
        self._hover = target
        return events

    def _hover_transition(self, event: MouseEvent, target: Hashable | None) -> list[PointerEvent]:
        if target == self._hover:
            return []
        events: list[PointerEvent] = []
        if self._hover is not None:
            events.append(PointerEvent("leave", self._hover, event))
        if target is not None:
            events.append(PointerEvent("enter", target, event))
        self._hover = target
        return events

    def _count_click(self, press: MouseEvent, target: Hashable) -> int:
        now = self._clock()
        last = self._last_click
        count = 1
        if (
            last is not None
            and last[0] == press.action
            and last[1] == target
            and abs(last[2] - press.x) <= self.click_slop
            and abs(last[3] - press.y) <= self.click_slop
            and now - last[4] <= self.click_interval
        ):
            count = min(3, last[5] + 1)
        self._last_click = (press.action, target, press.x, press.y, now, count)
        return count
