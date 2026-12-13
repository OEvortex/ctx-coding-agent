"""Real-time decode-speed meter for the sidebar STATS section.

The old live figure was ``chars / 4 / seconds-since-first-token``: a cumulative
average that (a) ignored every tool-call argument the model streamed and
(b) could only drift, never respond, as the model sped up or slowed down. This
meter keeps a short sliding window of emitted characters so the rate describes
*now*, and it counts every kind of model output — text, thinking and tool-call
arguments alike.

The character→token ratio is only used while streaming. At turn end the caller
reconciles against the provider's reported ``usage.output_tokens``; the estimate
exists because the number has to move before the turn finishes.
"""

from __future__ import annotations

from collections import deque

#: Rough English/code characters per token, used only for the live estimate.
CHARS_PER_TOKEN = 4.0

#: Sliding window (seconds) the live rate is averaged over. Long enough to be
#: stable at 30-100 tok/s, short enough that a stall shows up immediately.
DEFAULT_WINDOW = 2.0


class TpsMeter:
    """Tracks emitted characters and reports the current decode rate."""

    def __init__(
        self, window: float = DEFAULT_WINDOW, chars_per_token: float = CHARS_PER_TOKEN
    ) -> None:
        self._window = max(window, 0.01)
        self._cpt = chars_per_token
        self._samples: deque[tuple[float, int]] = deque()
        self._total = 0
        self._rate: float | None = None

    # -- input --------------------------------------------------------------

    def reset(self) -> None:
        """Start a new model call."""
        self._samples.clear()
        self._total = 0
        self._rate = None

    def note(self, chars: int, now: float) -> None:
        """Record ``chars`` emitted at monotonic time ``now``."""
        if chars <= 0:
            return
        self._total += chars
        self._samples.append((now, self._total))
        # Keep one sample that predates the window as the baseline, so the
        # rate never divides by a near-zero interval.
        while len(self._samples) > 2 and now - self._samples[1][0] >= self._window:
            self._samples.popleft()

    # -- output -------------------------------------------------------------

    def rate(self, now: float) -> float | None:
        """Tokens/second over the last window, or ``None`` before any output.

        Returns ``0.0`` when the newest sample is older than the window: the
        model is paused (thinking before its first token, or waiting on a
        tool), and reporting the last burst as "current" would be a lie.
        """
        if len(self._samples) < 2:
            fresh = bool(self._samples) and now - self._samples[-1][0] < self._window
            return self._rate if fresh else None
        t0, c0 = self._samples[0]
        t1, c1 = self._samples[-1]
        if now - t1 >= self._window:
            self._rate = 0.0
            return 0.0
        elapsed = t1 - t0
        if elapsed <= 0:
            return self._rate
        self._rate = (c1 - c0) / elapsed / self._cpt
        return self._rate

    @property
    def total_chars(self) -> int:
        """Characters emitted in this model call (all output kinds)."""
        return self._total

    @property
    def tokens(self) -> int:
        """Token estimate from the emitted characters (fallback for usage)."""
        return int(self._total / self._cpt) if self._total else 0
