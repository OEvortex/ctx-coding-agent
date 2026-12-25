"""Holiday awareness for vx: snow above the composer while it is Christmas.

A single plugin row (``holidays``) that mounts only in December, contributing a
band of falling snow and a greeting to the frame through ``ctx.tui``. It patches
no seam: the band is a plain ``on_frame_rows`` contribution and the motion is a
``on_tick`` callback, so unmounting it (a season rolls over, the row is disabled)
removes every trace from the next frame.

Every decision is a pure function here — :func:`season`, :func:`band_height`,
:func:`greeting_row`, :meth:`Snowfall.advance` — so the snowfall is tested
without a terminal. The contributor keeps one :class:`Snowfall` and advances it
on the ticker.
"""

from __future__ import annotations

import datetime as _dt
import math
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ctx.term import ansi, theme

#: Height of the snow band, in rows, when the frame can spare it.
BAND_ROWS = 4
#: A short frame folds the band down rather than pushing the composer off.
MIN_BAND_ROWS = 1
#: Frames shorter than this get no band at all.
MIN_FRAME_HEIGHT = 12
#: Characters ranked lightest to densest; a flake picks one by its weight.
FLAKES = "❄✳✴✽✹✵✰❆❄"
#: Per-flake brightness, so depth reads as depth: far flakes are dimmer.
SHADES = ("#4a5a78", "#7d91b5", "#b8c8e6", "#eaf1ff")
#: The greeting drawn on the top row of the band when it is tall enough.
GREETING = "Merry Christmas"
#: The greeting's colour; bright red reads on both light and dark backgrounds.
GREETING_COLOR = "#ff3b3b"
#: The window (month, first day, last day) the band shows in.
HOLIDAY_MONTH = 12
SEASON_START = 1
SEASON_END = 31


@dataclass(frozen=True)
class Season:
    """Whether it is the holiday window right now, and what to greet with."""

    active: bool
    greeting: str = ""


@dataclass
class Flake:
    """One flake: fractional position, wind drift, fall speed, glyph and shade."""

    x: float
    y: float
    dx: float = 0.0
    speed: float = 1.0
    glyph: str = "❄"
    shade: str = SHADES[1]
    sway: float = 0.0
    phase: float = 0.0


@dataclass
class Snowfall:
    """A fixed number of flakes in a box, advanced by elapsed seconds.

    ``advance`` wraps a flake that leaves the bottom back to the top and one that
    blows off the side to the other, so the band never thins out; ``resize``
    drops the flakes that no longer fit and tops the field back up.
    """

    width: int
    height: int
    flakes: list[Flake] = field(default_factory=list)
    #: Flakes per cell of the band; low enough to read as snow, not static.
    density: float = 1 / 26

    def __post_init__(self) -> None:
        self.width = max(1, self.width)
        self.height = max(1, self.height)
        if not self.flakes:
            self.populate()

    def populate(self, rng: random.Random | None = None) -> None:
        rng = rng or random.Random()
        self.flakes = [self._flake(rng) for _ in range(self._count())]

    def _count(self) -> int:
        return max(1, round(self.width * self.height * self.density))

    def _flake(self, rng: random.Random) -> Flake:
        weight = rng.random()
        return Flake(
            x=rng.random() * self.width,
            y=rng.random() * self.height,
            dx=(rng.random() - 0.5) * 0.6,
            speed=0.6 + weight * 1.8,
            glyph=FLAKES[min(len(FLAKES) - 1, int(weight * len(FLAKES)))],
            shade=SHADES[min(len(SHADES) - 1, int(weight * len(SHADES)))],
            sway=rng.random() * 2.2,
            phase=rng.random() * 6.28,
        )

    def resize(self, width: int, height: int) -> None:
        width, height = max(1, width), max(1, height)
        if (width, height) == (self.width, self.height):
            return
        self.width, self.height = width, height
        self.flakes = [f for f in self.flakes if f.y < height]
        for flake in self.flakes:
            flake.x %= width
        want = self._count()
        rng = random.Random()
        while len(self.flakes) < want:
            self.flakes.append(self._flake(rng))
        del self.flakes[want:]

    def advance(self, dt: float, now: float = 0.0) -> None:
        """Move every flake by ``dt`` seconds; ``now`` drives the sideways sway."""
        if dt <= 0 or not self.flakes:
            return
        step = min(dt, 0.25) * 6.0  # a stalled tick must not teleport a flake
        for flake in self.flakes:
            flake.y += flake.speed * step
            drift = flake.dx + 0.35 * (1 + flake.sway) * math.sin(now * 1.3 + flake.phase)
            flake.x = (flake.x + drift * step) % self.width
            if flake.y >= self.height:
                flake.y %= self.height

    def paint(self) -> list[str]:
        """The band as styled rows, with each flake's glyph and shade baked in."""
        glyphs = [[" "] * self.width for _ in range(self.height)]
        shades = [[""] * self.width for _ in range(self.height)]
        for flake in self.flakes:
            x = int(flake.x) % self.width
            y = int(flake.y) % self.height
            glyphs[y][x] = flake.glyph
            shades[y][x] = flake.shade
        return [
            "".join(_color(glyph, shade) for glyph, shade in zip(row, tint, strict=True))
            for row, tint in zip(glyphs, shades, strict=True)
        ]


def _color(glyph: str, shade: str) -> str:
    if glyph == " " or not shade:
        return " "
    return f"{ansi.fg(shade)}{glyph}{ansi.RESET}"


def season(today: _dt.date | None = None) -> Season:
    """The holiday window for ``today`` (default: the machine's date)."""
    day = today or _dt.date.today()
    if day.month != HOLIDAY_MONTH:
        return Season(False)
    return Season(SEASON_START <= day.day <= SEASON_END, GREETING)


def band_height(frame_height: int) -> int:
    """Rows the band may occupy in a frame this tall; 0 when it cannot fit."""
    if frame_height < MIN_FRAME_HEIGHT:
        return 0
    # Leave the transcript room: never more than a fifth of the frame.
    return max(MIN_BAND_ROWS, min(BAND_ROWS, frame_height // 5))


def greeting_row(width: int, text: str) -> str:
    """``text`` centred in the holiday tint, padded to exactly ``width`` cells."""
    if width <= 0:
        return ""
    if not text:
        return " " * width
    label = ansi.clip(text, max(0, width - 2))
    pad = max(0, (width - ansi.width(label)) // 2)
    tail = max(0, width - pad - ansi.width(label))
    return f"{' ' * pad}{ansi.fg(GREETING_COLOR, bold=True)}{label}{ansi.RESET}{' ' * tail}"


class SnowfallPlugin:
    """The running band: one simulation, advanced on the tick, painted per frame."""

    def __init__(self, *, greeting: str = GREETING) -> None:
        self.greeting = greeting
        self.snow: Snowfall | None = None
        self._last: float | None = None
        self._disposers: list[Callable[[], None]] = []

    def contribute(self, tui: Any) -> None:
        """Register the frame rows and the tick that moves them."""
        self._disposers = [tui.frame_rows(self._rows), tui.tick(self._tick)]

    def _tick(self, _frame: object) -> None:
        if self.snow is None:
            return
        now = time.monotonic()
        if self._last is None:
            self._last = now
            return
        dt = now - self._last
        self._last = now
        # Reduced motion freezes the field: the greeting still shows, flakes hold.
        if not theme.reduced_motion():
            self.snow.advance(dt, now)

    def _rows(self, frame: object) -> list[str]:
        height = band_height(getattr(frame, "height", 0) or 0)
        width = max(0, getattr(frame, "cols", 0) or 0)
        if height <= 0 or width <= 0:
            return []
        if self.snow is None:
            self.snow = Snowfall(width, height)
        else:
            self.snow.resize(width, height)
        rows = self.snow.paint()
        if height >= 2:
            rows[0] = greeting_row(width, self.greeting)
        return rows

    def dispose(self) -> None:
        for dispose in self._disposers:
            dispose()
        self._disposers = []


# -- the row ---------------------------------------------------------------


def apply(ctx: Any, config: Any) -> None:
    """Row body: draw only when it is the holiday window and ``ctx.tui`` exists."""
    _ = config
    if not season().active:
        return
    tui = ctx.get("tui")
    if tui is None:
        return
    plugin = SnowfallPlugin()
    plugin.contribute(tui)
    ctx.effect(plugin.dispose)


PLUGIN = apply

#: vx contributes this row to the ``tui`` bundle; it is inert outside December.
CONTRIBUTED_ROWS: tuple[tuple[str, str], ...] = (("holidays", "ctx.code.tui.holidays:PLUGIN"),)


def contribute_rows() -> None:
    """Add the holiday row to the ``tui`` bundle, once, before the profile composes."""
    from ctx.plugins.builtins import BUNDLES
    from ctx.plugins.loader import Row

    rows = BUNDLES.setdefault("tui", [])
    present = {getattr(row, "id", None) for row in rows}
    for row_id, name in CONTRIBUTED_ROWS:
        if row_id not in present:
            rows.append(Row(id=row_id, name=name))
            present.add(row_id)


__all__ = [
    "BAND_ROWS",
    "CONTRIBUTED_ROWS",
    "FLAKES",
    "GREETING",
    "GREETING_COLOR",
    "PLUGIN",
    "SHADES",
    "Flake",
    "Season",
    "Snowfall",
    "SnowfallPlugin",
    "apply",
    "band_height",
    "contribute_rows",
    "greeting_row",
    "season",
]
