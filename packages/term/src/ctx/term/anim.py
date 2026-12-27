"""Frame timing, easing, tweens, timelines, and springs for terminal animations.

The host owns the loop and the input; this module owns the clock math.
``FrameClock`` mirrors the adaptive rate in ``t.py``: work that overruns the
frame budget backs the rate down toward ``min_fps``, and a long stretch of
fast frames recovers toward the requested rate. ``Tween`` and ``Timeline``
sample pure functions of time so a dropped frame resumes where it should have
been rather than drifting, while ``Spring`` chases a moving target without a
fixed duration.
"""

from __future__ import annotations

import math
import time
from bisect import bisect_right
from collections.abc import Callable, Generator, Iterator, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

type Easing = Callable[[float], float]
type Value = float | tuple[float, ...] | list[float]
type Number = float | int


# -- easing ------------------------------------------------------------------


def linear(t: float) -> float:
    return t


def smoothstep(t: float) -> float:
    t = _clamp01(t)
    return t * t * (3.0 - 2.0 * t)


def quad_in(t: float) -> float:
    return t * t


def quad_out(t: float) -> float:
    return 1.0 - (1.0 - t) ** 2


def quad_in_out(t: float) -> float:
    if t < 0.5:
        return 2.0 * t * t
    return 1.0 - (-2.0 * t + 2.0) ** 2 / 2.0


def cubic_in(t: float) -> float:
    return t**3


def cubic_out(t: float) -> float:
    return 1.0 - (1.0 - t) ** 3


def cubic_in_out(t: float) -> float:
    if t < 0.5:
        return 4.0 * t**3
    return 1.0 - (-2.0 * t + 2.0) ** 3 / 2.0


def sine_in(t: float) -> float:
    return 1.0 - math.cos(t * math.pi / 2.0)


def sine_out(t: float) -> float:
    return math.sin(t * math.pi / 2.0)


def sine_in_out(t: float) -> float:
    return -(math.cos(math.pi * t) - 1.0) / 2.0


def back_out(t: float) -> float:
    c1 = 1.70158
    c3 = c1 + 1.0
    return 1.0 + c3 * (t - 1.0) ** 3 + c1 * (t - 1.0) ** 2


def bounce_out(t: float) -> float:
    n1 = 7.5625
    d1 = 2.75
    if t < 1.0 / d1:
        return n1 * t * t
    if t < 2.0 / d1:
        t -= 1.5 / d1
        return n1 * t * t + 0.75
    if t < 2.5 / d1:
        t -= 2.25 / d1
        return n1 * t * t + 0.9375
    t -= 2.625 / d1
    return n1 * t * t + 0.984375


def elastic_out(t: float) -> float:
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    c4 = 2.0 * math.pi / 3.0
    return 2.0 ** (-10.0 * t) * math.sin((t * 10.0 - 0.75) * c4) + 1.0


class EasingName(StrEnum):
    """Built-in easing names accepted by :func:`resolve_easing`."""

    LINEAR = "linear"
    SMOOTHSTEP = "smoothstep"
    QUAD_IN = "quad_in"
    QUAD_OUT = "quad_out"
    QUAD_IN_OUT = "quad_in_out"
    CUBIC_IN = "cubic_in"
    CUBIC_OUT = "cubic_out"
    CUBIC_IN_OUT = "cubic_in_out"
    SINE_IN = "sine_in"
    SINE_OUT = "sine_out"
    SINE_IN_OUT = "sine_in_out"
    BACK_OUT = "back_out"
    BOUNCE_OUT = "bounce_out"
    ELASTIC_OUT = "elastic_out"


EASINGS: dict[str, Easing] = {
    "linear": linear,
    "smoothstep": smoothstep,
    "quad_in": quad_in,
    "quad_out": quad_out,
    "quad_in_out": quad_in_out,
    "cubic_in": cubic_in,
    "cubic_out": cubic_out,
    "cubic_in_out": cubic_in_out,
    "sine_in": sine_in,
    "sine_out": sine_out,
    "sine_in_out": sine_in_out,
    "back_out": back_out,
    "bounce_out": bounce_out,
    "elastic_out": elastic_out,
}


def resolve_easing(easing: str | Easing | EasingName) -> Easing:
    """A callable for a name in ``EASINGS``; callables pass through."""
    if isinstance(easing, str):
        try:
            return EASINGS[easing]
        except KeyError as exc:
            names = ", ".join(sorted(EASINGS))
            raise ValueError(f"unknown easing {easing!r}; choose from {names}") from exc
    return easing


def _clamp01(t: float) -> float:
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return t


# -- interpolation -----------------------------------------------------------


def lerp(a: Number, b: Number, t: float) -> float:
    return a + (b - a) * t


def mix(a: Value, b: Value, t: float) -> float | tuple[float, ...]:
    """Interpolate two scalars or two equal-length vectors."""
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return lerp(a, b, t)
    if isinstance(a, (int, float)) or isinstance(b, (int, float)):
        raise ValueError("cannot mix a scalar with a vector")
    if len(a) != len(b):
        raise ValueError(f"cannot mix vectors of length {len(a)} and {len(b)}")
    return tuple(lerp(x, y, t) for x, y in zip(a, b, strict=True))


def _snap(value: Value) -> Value:
    if isinstance(value, (int, float)):
        return value
    return tuple(value)


# -- tween -------------------------------------------------------------------


@dataclass(frozen=True)
class Tween:
    """A value animated over ``duration`` seconds, sampled with ``at(time)``.

    ``loop`` wraps progress back to zero; ``yoyo`` plays forward then backward
    and implies looping. Both are keyed off absolute time, so the tween never
    drifts when a frame is late.
    """

    start: Value
    end: Value
    duration: float
    easing: str | Easing = "linear"
    delay: float = 0.0
    loop: bool = False
    yoyo: bool = False

    def at(self, time: float) -> Value:
        elapsed = time - self.delay
        if elapsed < 0.0:
            return _snap(self.start)
        if self.duration <= 0.0:
            return _snap(self.end)
        progress = elapsed / self.duration
        if self.yoyo:
            cycle = progress % 2.0
            progress = 2.0 - cycle if cycle > 1.0 else cycle
        elif self.loop:
            progress %= 1.0
        elif progress >= 1.0:
            return _snap(self.end)
        eased = resolve_easing(self.easing)(_clamp01(progress))
        return mix(self.start, self.end, eased)


# -- timeline ----------------------------------------------------------------


@dataclass(frozen=True)
class _Keyframes:
    times: tuple[float, ...]
    values: tuple[Value, ...]
    easing: Easing


class Timeline:
    """Named keyframed tracks sampled at a single time."""

    def __init__(self) -> None:
        self._tracks: dict[str, _Keyframes] = {}

    def add(
        self, name: str, keys: Sequence[tuple[float, Value]], *, easing: str | Easing = "linear"
    ) -> None:
        if not keys:
            raise ValueError("a timeline track needs at least one key")
        ordered = sorted(keys, key=lambda key: key[0])
        self._tracks[name] = _Keyframes(
            times=tuple(time_value for time_value, _ in ordered),
            values=tuple(_snap(value) for _, value in ordered),
            easing=resolve_easing(easing),
        )

    @property
    def duration(self) -> float:
        if not self._tracks:
            return 0.0
        return max(track.times[-1] for track in self._tracks.values())

    def value(self, name: str, time: float) -> Value:
        track = self._tracks[name]
        times, values = track.times, track.values
        if time <= times[0]:
            return _snap(values[0])
        if time >= times[-1]:
            return _snap(values[-1])
        index = max(0, bisect_right(times, time) - 1)
        start_time, end_time = times[index], times[index + 1]
        if end_time <= start_time:
            return _snap(values[index + 1])
        progress = (time - start_time) / (end_time - start_time)
        return mix(values[index], values[index + 1], track.easing(progress))

    def sample(self, time: float) -> dict[str, Value]:
        return {name: self.value(name, time) for name in self._tracks}


# -- spring ------------------------------------------------------------------


@dataclass
class Spring:
    """Damped harmonic motion toward a target, integrated in small substeps."""

    value: float = 0.0
    target: float = 0.0
    velocity: float = field(default=0.0, init=False)
    stiffness: float = field(default=120.0, kw_only=True)
    damping: float = field(default=18.0, kw_only=True)
    mass: float = field(default=1.0, kw_only=True)

    def __post_init__(self) -> None:
        if self.mass <= 0.0:
            raise ValueError("spring mass must be positive")
        if self.stiffness < 0.0 or self.damping < 0.0:
            raise ValueError("spring stiffness and damping cannot be negative")

    def impulse(self, velocity: float) -> None:
        self.velocity += velocity

    def step(self, dt: float) -> float:
        if dt <= 0.0:
            return self.value
        substeps = max(1, math.ceil(dt * 240.0))
        h = dt / substeps
        for _ in range(substeps):
            pull = self.stiffness * (self.target - self.value)
            accel = (pull - self.damping * self.velocity) / self.mass
            self.velocity += accel * h
            self.value += self.velocity * h
        return self.value


# -- oscillator --------------------------------------------------------------


@dataclass(frozen=True)
class Oscillator:
    """A ping-pong value between ``lo`` and ``hi`` once per ``period``."""

    period: float = 1.0
    lo: float = 0.0
    hi: float = 1.0
    phase: float = 0.0
    easing: str | Easing = "sine_in_out"

    def at(self, time: float) -> float:
        if self.period <= 0.0:
            return self.lo
        u = (time / self.period + self.phase) % 1.0
        triangle = 1.0 - abs(2.0 * u - 1.0)
        eased = resolve_easing(self.easing)(triangle)
        return lerp(self.lo, self.hi, eased)


# -- frame clock -------------------------------------------------------------


class FrameClock:
    """An adaptive frame-rate generator for terminal animation loops.

    Yields ``(elapsed, dt)`` at the start of every frame. When the body takes
    longer than 92% of the budget four times in a row the interval grows by
    15%; after 120 frames with headroom it shrinks by 10%, clamped between
    ``min_fps`` and the requested ``fps``.
    """

    def __init__(
        self,
        fps: float = 30.0,
        *,
        min_fps: float = 10.0,
        adaptive: bool = True,
        max_dt: float = 0.08,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if fps <= 0.0 or min_fps <= 0.0:
            raise ValueError("fps and min_fps must be positive")
        if min_fps > fps:
            raise ValueError("min_fps cannot exceed fps")
        if max_dt <= 0.0:
            raise ValueError("max_dt must be positive")
        self._max_fps = float(fps)
        self._min_fps = float(min_fps)
        self._adaptive = adaptive
        self._max_dt = float(max_dt)
        self._monotonic = monotonic
        self._sleep = sleep
        self.reset()

    def reset(self) -> None:
        self._interval = 1.0 / self._max_fps
        self._last: float | None = None
        self._elapsed = 0.0
        self._slow = 0
        self._fast = 0

    @property
    def fps(self) -> float:
        return 1.0 / self._interval

    @property
    def interval(self) -> float:
        return self._interval

    def tick(self) -> Generator[tuple[float, float], None, None]:
        """Yield ``(elapsed, dt)`` per frame, sleeping out the remaining budget."""
        while True:
            now = self._monotonic()
            if self._last is None:
                dt = 1.0 / self._max_fps
            else:
                dt = min(self._max_dt, max(0.0, now - self._last))
            self._last = now
            self._elapsed += dt
            yield self._elapsed, dt
            work = self._monotonic() - now
            self._adapt(work)
            remaining = self._interval - work
            if remaining > 0.0:
                self._sleep(remaining)

    def run(self) -> Iterator[tuple[float, float]]:
        return self.tick()

    def _adapt(self, work: float) -> None:
        if not self._adaptive:
            return
        if work > self._interval * 0.92:
            self._slow += 1
            self._fast = 0
            if self._slow >= 4:
                slowest = 1.0 / self._min_fps
                self._interval = min(slowest, self._interval * 1.15)
                self._slow = 0
        else:
            self._fast += 1
            self._slow = 0
            if self._fast >= 120 and self._interval > 1.0 / self._max_fps:
                self._interval = max(1.0 / self._max_fps, self._interval / 1.1)
                self._fast = 0


def drive(
    paint: Callable[[float, float], None],
    *,
    clock: FrameClock | None = None,
    update: Callable[[float, float], None] | None = None,
    max_frames: int | None = None,
) -> None:
    """Run ``update(t, dt)`` then ``paint(t, dt)`` once per frame."""
    clock = clock if clock is not None else FrameClock()
    count = 0
    ticks = clock.tick()
    try:
        while max_frames is None or count < max_frames:
            elapsed, dt = next(ticks)
            if update is not None:
                update(elapsed, dt)
            paint(elapsed, dt)
            count += 1
    finally:
        ticks.close()
