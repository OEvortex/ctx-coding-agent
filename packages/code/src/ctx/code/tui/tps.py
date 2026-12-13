"""Real-time decode-speed meter for the sidebar STATS section.

The old live figure was ``chars / 4 / seconds-since-first-token``: a cumulative
average that (a) ignored every tool-call argument the model streamed and
(b) could only drift, never respond, as the model sped up or slowed down. This
meter keeps a short sliding window of emitted characters so the rate describes
*now*, and it counts every kind of model output — text, thinking and tool-call
arguments alike.

Arrival is not emission. A gateway that buffers the response delivers an entire
turn's deltas in one flush, microseconds apart: dividing those characters by the
few milliseconds they took to arrive reported absurd rates (a 2m30s turn read as
34k tok/s). When the deltas within the window are bunched, the windowed rate is
measuring the network, not the model, so the meter reports the call's average
instead — the only figure the arrival pattern can honestly support.

The character→token ratio is only used while streaming. At turn end the caller
reconciles against the provider's reported ``usage.output_tokens``.
"""

from __future__ import annotations

from collections import deque
from itertools import pairwise

#: Rough English/code characters per token, used only for the live estimate.
CHARS_PER_TOKEN = 4.0

#: Sliding window (seconds) the live rate is averaged over. Long enough to be
#: stable at 30-100 tok/s, short enough that a stall shows up immediately.
DEFAULT_WINDOW = 2.0

#: Deltas closer together than this are one flush, not one emission each.
BURST_GAP = 0.01

#: Shortest span a windowed rate may divide by, so a two-sample micro-burst
#: cannot read as a rate no model can produce.
MIN_SPAN = 0.2


class TpsMeter:
    """Tracks emitted characters and reports the current decode rate."""

    def __init__(
        self,
        window: float = DEFAULT_WINDOW,
        chars_per_token: float = CHARS_PER_TOKEN,
        burst_gap: float = BURST_GAP,
        min_span: float = MIN_SPAN,
    ) -> None:
        self._window = max(window, 0.01)
        self._cpt = chars_per_token
        self._burst_gap = burst_gap
        self._min_span = min_span
        self._samples: deque[tuple[float, int]] = deque()
        self._total = 0
        self._rate: float | None = None
        self._call_start: float | None = None
        self._buffered = False

    # -- input --------------------------------------------------------------

    def begin(self, now: float) -> None:
        """A model call starts at ``now``; the average is measured from here.

        The call start, not the first token, is what a buffered provider leaves
        observable: the model has been generating since the request went out, so
        dividing by that span is the honest rate even when every delta lands in
        the last instant of it.
        """
        self.reset()
        self._call_start = now

    def reset(self) -> None:
        """Start a new model call."""
        self._samples.clear()
        self._total = 0
        self._rate = None
        self._call_start = None
        self._buffered = False

    def note(self, chars: int, now: float) -> None:
        """Record ``chars`` emitted at monotonic time ``now``."""
        if chars <= 0:
            return
        if not self._samples and self._call_start is None:
            self._call_start = now
        self._total += chars
        self._samples.append((now, self._total))
        self._detect_burst()
        # Keep one sample that predates the window as the baseline, so the
        # rate never divides by a near-zero interval.
        while len(self._samples) > 2 and now - self._samples[1][0] >= self._window:
            self._samples.popleft()

    def _detect_burst(self) -> None:
        if self._buffered or len(self._samples) < 4:
            return
        gaps = sorted(b - a for a, b in pairwise(sample[0] for sample in self._samples))
        if gaps[len(gaps) // 2] < self._burst_gap:
            self._buffered = True

    # -- output -------------------------------------------------------------

    @property
    def buffered(self) -> bool:
        """Whether the deltas arrived bunched, i.e. the stream was not live."""
        return self._buffered

    def rate(self, now: float) -> float | None:
        """Tokens/second over the last window, or ``None`` before any output.

        Returns ``0.0`` when the newest sample is older than the window: the
        model is paused (thinking before its first token, or waiting on a
        tool), and reporting the last burst as "current" would be a lie.
        """
        if not self._samples:
            return None
        if now - self._samples[-1][0] >= self._window:
            self._rate = 0.0
            return 0.0
        # Under four samples there is no window to speak of, and no way to tell a
        # flush from a fast stream: the call average is the only honest figure.
        if self._buffered or len(self._samples) < 4:
            self._rate = self.average(now)
            return self._rate
        t0, c0 = self._samples[0]
        t1, c1 = self._samples[-1]
        elapsed = max(t1 - t0, self._min_span)
        self._rate = (c1 - c0) / elapsed / self._cpt
        return self._rate

    def average(self, now: float) -> float:
        """Tokens/second across the whole call so far."""
        start = self._call_start if self._call_start is not None else now
        elapsed = max(now - start, self._min_span)
        return self._total / elapsed / self._cpt

    @property
    def total_chars(self) -> int:
        """Characters emitted in this model call (all output kinds)."""
        return self._total

    @property
    def tokens(self) -> int:
        """Token estimate from the emitted characters (fallback for usage)."""
        return int(self._total / self._cpt) if self._total else 0
