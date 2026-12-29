"""Timers for the ctx.term application runtime."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

__all__ = ["Timer"]


class Timer:
    """A callback scheduled against an app's monotonic clock."""

    def __init__(
        self,
        app: Any,
        delay: float,
        callback: Callable[[], None],
        *,
        repeat: bool | int = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.app = app
        self.delay = max(0.0, float(delay))
        self.callback = callback
        self.clock = clock
        self.paused = False
        self.done = False
        self._next = clock() + self.delay
        if repeat is False:
            self.remaining: int | None = 1
        elif repeat is True:
            self.remaining = None
        else:
            self.remaining = max(1, int(repeat))

    @property
    def active(self) -> bool:
        return not self.done and not self.paused

    def pause(self) -> None:
        if not self.paused and not self.done:
            self.paused = True
            self._remaining = max(0.0, self._next - self.clock())

    def resume(self) -> None:
        if self.paused and not self.done:
            self.paused = False
            self._next = self.clock() + getattr(self, "_remaining", self.delay)

    def stop(self) -> None:
        self.done = True

    def _tick(self, now: float) -> bool:
        if self.done or self.paused or now < self._next:
            return False
        self.callback()
        if self.remaining is not None:
            self.remaining -= 1
            if self.remaining <= 0:
                self.done = True
                return True
        self._next = now + self.delay
        return True
