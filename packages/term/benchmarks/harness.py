"""Timing harness: warm up, repeat, report median and p95.

Stdlib only, and no pytest. The numbers are meant to be reproduced by anyone
who clones the repo, so ``bench.py`` builds every fixture itself and the only
input is how long to measure for.

A single ``perf_counter`` pair around one call measures the machine's noise as
much as the code, so each case is warmed and then called repeatedly, and the
report shows the median (what a steady session sees) and the 95th percentile
(what a loaded machine still owes). Peak RSS comes from ``getrusage`` after a
case has run its iterations, i.e. what that path costs the process at most.
"""

from __future__ import annotations

import gc
import os
import platform
import resource
import statistics
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Stats:
    """One case's result."""

    name: str
    iters: int
    median_us: float
    p95_us: float
    best_us: float

    @property
    def ops_per_s(self) -> float:
        return 1_000_000.0 / self.median_us if self.median_us > 0 else float("inf")

    def line(self) -> str:
        return (
            f"{self.name:<28}{self.median_us:>10.1f}{self.ops_per_s:>12.0f}"
            f"{self.p95_us:>11.1f}{self.iters:>8}"
        )


HEADER = f"{'case':<28}{'median µs':>10}{'ops/s':>12}{'p95 µs':>11}{'iters':>8}"


def _percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1, round(fraction * (len(sorted_values) - 1)))
    return sorted_values[index]


def measure(
    fn: Callable[[], object],
    *,
    budget_s: float = 0.25,
    warmup: int = 3,
    min_iters: int = 5,
    max_iters: int = 2000,
) -> tuple[float, float, float, int]:
    """Call ``fn`` repeatedly; return ``(median_us, p95_us, best_us, iters)``.

    Runs until ``budget_s`` has elapsed *and* at least ``min_iters`` samples
    exist, so a 10 ms case gets a couple of dozen samples and a 2 µs case
    settles instead of measuring one cold call.
    """
    for _ in range(warmup):
        fn()
    samples: list[float] = []
    started = time.perf_counter()
    while True:
        began = time.perf_counter_ns()
        fn()
        samples.append((time.perf_counter_ns() - began) / 1000.0)
        if len(samples) >= max_iters:
            break
        if len(samples) >= min_iters and time.perf_counter() - started >= budget_s:
            break
    ordered = sorted(samples)
    return (statistics.median(samples), _percentile(ordered, 0.95), ordered[0], len(samples))


def run_case(
    name: str,
    fn: Callable[[], object],
    *,
    budget_s: float = 0.25,
    warmup: int = 3,
    min_iters: int = 5,
    max_iters: int = 2000,
) -> Stats:
    gc.collect()
    median, p95, best, iters = measure(
        fn, budget_s=budget_s, warmup=warmup, min_iters=min_iters, max_iters=max_iters
    )
    return Stats(name=name, iters=iters, median_us=median, p95_us=p95, best_us=best)


#: What a benchmark run needs pinned so two machines measure the same work: a
#: colour terminal with Unicode math, no theme override, narrow ambiguous
#: widths -- exactly what the test suite's ``conftest`` pins. A developer shell
#: with ``TERM=dumb`` would otherwise benchmark the ASCII fallback path.
PINNED_ENV = {"TERM": "xterm-256color"}
SCRUBBED_ENV = (
    "NO_COLOR",
    "FORCE_COLOR",
    "CLICOLOR_FORCE",
    "COLORTERM",
    "COLORFGBG",
    "VX_THEME",
    "VX_AMBIGUOUS_WIDTH",
    "VX_LATEX_UNICODE",
    "NO_UNICODE",
    "ASCII_ONLY",
    "VX_REDUCED_MOTION",
)


def pin_environment() -> dict[str, str]:
    """Force the render environment the numbers are quoted for."""
    for name in SCRUBBED_ENV:
        os.environ.pop(name, None)
    for name, value in PINNED_ENV.items():
        os.environ[name] = value
    from ctx.term import theme

    theme.apply_theme(theme.VX_DARK)
    return dict(PINNED_ENV)


def peak_rss_mib() -> float:
    """Peak resident set of this process, in MiB, whatever the platform counts."""
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux reports KiB, macOS bytes.
    if sys.platform == "darwin":
        return usage / (1024 * 1024)
    return usage / 1024


def environment() -> list[str]:
    """What the numbers depend on, so two runs can be compared honestly."""
    return [
        f"python {platform.python_version()} ({platform.python_implementation()})",
        f"platform {platform.platform()}",
        f"machine {platform.machine()}, {os.cpu_count()} cpus",
    ]


def report(stats: Iterable[Stats], *, title: str = "ctx.term benchmarks") -> str:
    """The printable table for a finished run."""
    lines = [title, "", *environment(), "", HEADER, "-" * len(HEADER)]
    lines.extend(item.line() for item in stats)
    lines.extend(["", f"peak RSS: {peak_rss_mib():.1f} MiB"])
    return "\n".join(lines)
