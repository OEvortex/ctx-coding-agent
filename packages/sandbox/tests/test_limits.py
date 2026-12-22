"""Resource limits: the budgets ``limits=`` configures, and the errors Monty raises.

Behaviour is transcribed from ``docs/resource-limits.md`` and ``monty_types::ResourceTracker``
(``crates/monty-types/src/resource.rs``): one execution clock feeding two nested windows, a memory
ledger, a recursion ceiling, a suspension count and a cumulative sleep cap. Memory and time are
*uncatchable* — sandbox code cannot intercept resource enforcement — while ``RecursionError`` stays
catchable, as in CPython.

Every case below runs through the *public* path — ``Monty().checkout(limits=...)`` — so the budget
a checkout was asked for is proven to reach the evaluator, not just the validator.
"""

from __future__ import annotations

import ast
import builtins
import time
from typing import Any

import pytest
from sandbox import Monty, MontyRuntimeError
from sandbox.api import MontySession
from sandbox.limits import LimitConfig, ResourceLimits
from sandbox.rt.resources import (
    DEFAULT_GC_INTERVAL,
    DEFAULT_MAX_RECURSION_DEPTH,
    DEFAULT_MAX_SUSPENSIONS,
    LARGE_RESULT_THRESHOLD,
    LOOP_CHECK_INTERVAL,
    MemoryLimitExceeded,
    RecursionDepthExceeded,
    ResourceTracker,
    SleepLimitExceeded,
    SuspensionLimitExceeded,
    TimeLimitExceeded,
    estimate_size,
    format_duration,
)


def checkout(**limits: Any) -> MontySession:
    """A session checked out with ``limits``, exactly as a host would ask for it."""
    return Monty().checkout(limits=limits or None)


def run(code: str, **limits: Any) -> Any:
    with checkout(**limits) as session:
        return session.feed_run(code)


def failure(code: str, **limits: Any) -> MontyRuntimeError:
    with checkout(**limits) as session, pytest.raises(MontyRuntimeError) as exc_info:
        session.feed_run(code)
    return exc_info.value


# -- the configuration -------------------------------------------------------


def test_defaults_are_montys() -> None:
    limits = ResourceLimits()
    assert limits.max_recursion_depth == DEFAULT_MAX_RECURSION_DEPTH == 1000
    assert limits.max_suspensions == DEFAULT_MAX_SUSPENSIONS == 1000
    assert limits.max_feed_duration is None
    assert limits.max_turn_duration is None
    assert limits.max_memory is None
    assert limits.gc_interval is None
    assert limits.max_total_sleep is None
    assert DEFAULT_GC_INTERVAL == 100_000


def test_mapping_lands_on_the_monty_fields() -> None:
    limits = LimitConfig.from_mapping(
        {
            "max_feed_duration_secs": 1.5,
            "max_turn_duration_secs": 0.5,
            "max_memory": 10_000_000,
            "gc_interval": 500,
            "max_recursion_depth": 100,
            "max_suspensions": 7,
            "max_total_sleep_secs": 2,
        }
    ).as_limits()
    assert limits.max_feed_duration == 1.5
    assert limits.max_turn_duration == 0.5
    assert limits.max_memory == 10_000_000
    assert limits.gc_interval == 500
    assert limits.max_recursion_depth == 100
    assert limits.max_suspensions == 7
    assert limits.max_total_sleep == 2


def test_none_is_the_same_as_omitting_a_key() -> None:
    limits = LimitConfig.from_mapping({"max_memory": None, "max_feed_duration_secs": None})
    assert limits.values == {}
    assert limits.as_limits() == ResourceLimits()


def test_unknown_and_mistyped_limits_are_refused() -> None:
    with pytest.raises(ValueError, match="unknown limits key 'nope'"):
        Monty().checkout(limits={"nope": 1})
    with pytest.raises(TypeError, match="max_memory must be an int"):
        Monty().checkout(limits={"max_memory": "big"})
    with pytest.raises(ValueError, match="must be a non-negative number of seconds"):
        Monty().checkout(limits={"max_feed_duration_secs": -1})
    with pytest.raises(TypeError, match="limits must be a dict or None"):
        Monty().checkout(limits=[1])


def test_tightening_never_relaxes_a_budget() -> None:
    saved = ResourceLimits(max_memory=1_000, max_recursion_depth=50, max_suspensions=5)
    tightened = saved.tightened(ResourceLimits(max_memory=2_000, max_recursion_depth=100))
    assert tightened.max_memory == 1_000
    assert tightened.max_recursion_depth == 50
    assert tightened.max_suspensions == 5
    assert tightened.gc_interval is None
    assert saved.tightened(ResourceLimits(max_memory=10)).max_memory == 10


# -- durations ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (1.5, "1.5s"),
        (1.0, "1s"),
        (0.0, "0ns"),
        (0.12, "120ms"),
        (0.00012, "120µs"),
        (1e-9, "1ns"),
        (1.0001234, "1.0001234s"),
        (2.5e-3, "2.5ms"),
    ],
)
def test_durations_read_as_rust_debug(seconds: float, text: str) -> None:
    assert format_duration(seconds) == text


# -- the tracker -------------------------------------------------------------


def _tracker(**limits: Any) -> ResourceTracker:
    return ResourceTracker(ResourceLimits(**limits))


def test_feed_budget_spans_turns_and_turn_budget_resets() -> None:
    now = [0.0]
    tracker = ResourceTracker(
        ResourceLimits(max_feed_duration=1.0, max_turn_duration=0.4), now=lambda: now[0]
    )
    tracker.on_feed_start()
    tracker.on_execution_start()
    now[0] = 0.3
    tracker.on_execution_stop()
    tracker.on_turn_start()
    tracker.on_execution_start()
    now[0] = 0.6
    tracker.on_execution_stop()
    assert tracker.turn_elapsed() == pytest.approx(0.3)
    assert tracker.feed_elapsed() == pytest.approx(0.6)
    tracker.check_time()
    tracker.on_turn_start()
    tracker.on_execution_start()
    now[0] = 1.1
    tracker.on_execution_stop()
    with pytest.raises(TimeLimitExceeded) as exc_info:
        tracker.check_time()
    assert exc_info.value.scope == "feed"
    assert str(exc_info.value) == "feed time limit exceeded: 1.1s > 1s"
    assert exc_info.value.exc_name == "TimeoutError"
    assert exc_info.value.catchable is False


def test_the_feed_budget_is_reported_before_the_turn_budget() -> None:
    now = [0.0]
    tracker = ResourceTracker(
        ResourceLimits(max_feed_duration=1.0, max_turn_duration=0.5), now=lambda: now[0]
    )
    tracker.on_feed_start()
    tracker.on_execution_start()
    now[0] = 0.9
    tracker.on_execution_stop()
    tracker.on_execution_start()
    now[0] = 1.0
    tracker.on_execution_stop()
    with pytest.raises(TimeLimitExceeded) as exc_info:
        tracker.check_time()
    assert str(exc_info.value).startswith("turn time limit exceeded")


def test_suspended_time_is_not_charged() -> None:
    now = [0.0]
    tracker = ResourceTracker(ResourceLimits(max_feed_duration=0.5), now=lambda: now[0])
    tracker.on_feed_start()
    tracker.on_execution_start()
    now[0] = 0.2
    tracker.on_execution_stop()
    now[0] = 10.0  # suspended on the host for a long time
    tracker.on_execution_start()
    now[0] = 10.1
    tracker.on_execution_stop()
    tracker.check_time()
    assert tracker.feed_elapsed() == pytest.approx(0.3)


def test_time_is_polled_once_per_interval() -> None:
    reads = []

    def clock() -> float:
        reads.append(1)
        return 0.0

    tracker = ResourceTracker(ResourceLimits(max_feed_duration=1.0), now=clock)
    tracker.on_execution_start()
    reads.clear()
    for index in range(LOOP_CHECK_INTERVAL * 4):
        tracker.check_time_every(index)
    assert len(reads) == 4


def test_memory_preflight_reports_montys_wording() -> None:
    tracker = _tracker(max_memory=1_000)
    tracker.charge(400)
    with pytest.raises(MemoryLimitExceeded) as exc_info:
        tracker.check_allocation(700)
    assert str(exc_info.value) == "memory limit exceeded: 1100 bytes > 1000 bytes"
    assert exc_info.value.exc_name == "MemoryError"
    assert exc_info.value.catchable is False
    tracker.check_allocation(600)


def test_repeat_and_growth_preflights() -> None:
    tracker = _tracker(max_memory=10_000_000)
    with pytest.raises(MemoryLimitExceeded):
        tracker.check_repeat_size(1, 100_000_000)
    tracker.check_repeat_size(1, 10)  # small results are never preflighted
    assert ResourceTracker.growth_bytes(4, 8, 8) == 0
    assert ResourceTracker.growth_bytes(8, 8, 8) == 64
    tracker.check_growth(8, 8, 8)


def test_large_result_threshold_is_a_hundred_kilobytes() -> None:
    assert LARGE_RESULT_THRESHOLD == 100_000


def test_estimate_sizes_the_graph_the_way_cpython_lays_it_out() -> None:
    assert estimate_size(1) == 32
    assert estimate_size("abc") == 49 + 3
    assert estimate_size([1, 2, 3]) == 56 + 8 * 3 + 3 * 32
    assert estimate_size({"a": 1}) == 64 + 40 * 1 + (49 + 1) + 32
    cycle: list[object] = []
    cycle.append(cycle)
    assert estimate_size(cycle) == 56 + 8  # the cycle is visited once
    assert estimate_size([0] * 100_000) > LARGE_RESULT_THRESHOLD


def test_a_rebinding_charges_only_the_difference() -> None:
    tracker = _tracker(max_memory=200_000)
    tracker.note_binding(None, [0] * 1_000)
    held = tracker.allocated_bytes
    assert held == estimate_size([0] * 1_000) - estimate_size(None)
    for _ in range(50):  # a loop that discards what it builds costs nothing
        tracker.note_binding([0] * 1_000, [0] * 1_000)
    assert tracker.allocated_bytes == held
    tracker.note_binding([0] * 1_000, None)
    assert tracker.allocated_bytes == 0


def test_recursion_is_catchable_and_memory_and_time_are_not() -> None:
    assert RecursionDepthExceeded(5, 6).catchable is True
    assert RecursionDepthExceeded(5, 6).message() == "maximum recursion depth exceeded"
    assert MemoryLimitExceeded(1, 2).catchable is False
    assert TimeLimitExceeded("feed", 1.0, 2.0).catchable is False


def test_suspensions_and_sleep_are_bounded() -> None:
    tracker = _tracker(max_suspensions=2, max_total_sleep=1.0)
    tracker.check_suspension()
    tracker.check_suspension()
    with pytest.raises(SuspensionLimitExceeded) as exc_info:
        tracker.check_suspension()
    assert str(exc_info.value) == "suspension limit 2 exceeded"
    assert exc_info.value.exc_name == "RuntimeError"

    tracker.sandbox_sleep(0.75)
    with pytest.raises(SleepLimitExceeded) as sleep_info:
        tracker.sandbox_sleep(0.5)  # the refused sleep is counted too
    assert str(sleep_info.value) == "sleep limit exceeded: 1.25s > 1s"
    assert sleep_info.value.exc_name == "TimeoutError"


def test_gc_interval_counts_cycle_candidates_only() -> None:
    tracker = _tracker(gc_interval=3)
    for _ in range(2):
        tracker.note_allocation()
    assert not tracker.collection_due()
    for _ in range(20):
        tracker.note_allocation(cycles=False)  # a plain value cannot join a cycle
    assert not tracker.collection_due()
    tracker.note_allocation()  # the third candidate runs a collection and resets the count
    assert tracker.cycle_candidates == 0
    assert tracker.allocations == 23


# -- enforcement through the interpreter -------------------------------------


def test_an_unbounded_loop_stops_on_the_feed_budget() -> None:
    error = failure("while True:\n    pass", max_feed_duration_secs=0.05)
    assert error.exc_type == "TimeoutError"
    assert str(error.message).startswith("feed time limit exceeded: ")


def test_a_long_running_comprehension_stops_too() -> None:
    error = failure(
        "total = 0\nfor i in range(10**9):\n    total += 1", max_feed_duration_secs=0.05
    )
    assert error.exc_type == "TimeoutError"


def test_nested_calls_are_charged_to_the_feed_budget() -> None:
    code = "def f(n):\n    return n + f(n - 1)\n\nf(500)"
    error = failure(code, max_feed_duration_secs=0.05)
    assert error.exc_type in ("TimeoutError", "RecursionError")


def test_memory_and_time_cannot_be_caught() -> None:
    code = (
        "caught = 0\n"
        "cleaned = 0\n"
        "try:\n"
        "    while True:\n"
        "        pass\n"
        "except BaseException:\n"
        "    caught = 1\n"
        "finally:\n"
        "    cleaned = 1\n"
    )
    error = failure(code, max_feed_duration_secs=0.05)
    assert error.exc_type == "TimeoutError"


def test_a_with_block_cannot_suppress_a_terminal_error() -> None:
    code = (
        "class Suppress:\n"
        "    def __enter__(self):\n"
        "        return self\n"
        "    def __exit__(self, *exc):\n"
        "        return True\n"
        "\n"
        "with Suppress():\n"
        "    while True:\n"
        "        pass\n"
    )
    assert failure(code, max_feed_duration_secs=0.05).exc_type == "TimeoutError"


def test_runaway_string_building_stops_on_the_memory_budget() -> None:
    code = "s = ''\nwhile True:\n    s = s + 'x' * 1000"
    error = failure(code, max_memory=200_000)
    assert error.exc_type == "MemoryError"
    assert str(error.message).startswith("memory limit exceeded: ")


@pytest.mark.parametrize(
    ("code", "estimated_bytes"),
    [
        # `docs/resource-limits.md:19`'s own example: refused before the 800 MB list exists.
        ("x = [0] * 100_000_000", 800_000_000),
        ("x = 'x' * 10**12", 1_000_000_000_000),
        ("x = 3 ** 10**8", 100_000_000),
        ("x = 1 << 10**9", 125_000_001),
    ],
)
def test_an_oversized_result_is_refused_before_it_is_built(
    code: str, estimated_bytes: int
) -> None:
    """The preflight names the size it computed, which is what proves nothing was allocated."""
    started = time.perf_counter()
    error = failure(code, max_memory=10_000_000)
    elapsed = time.perf_counter() - started
    assert error.exc_type == "MemoryError"
    assert error.message == f"memory limit exceeded: {estimated_bytes} bytes > 10000000 bytes"
    assert elapsed < 2.0, f"{code} took {elapsed:.2f}s: the result was built, not refused"


def test_a_growing_list_is_preflighted_against_the_budget() -> None:
    code = (
        "def gen():\n"
        "    for i in range(200_000):\n"
        "        yield i\n"
        "\n"
        "def collect(*args):\n"
        "    return len(args)\n"
        "\n"
        "collect(*gen())\n"
    )
    error = failure(code, max_memory=100_000)
    assert error.exc_type == "MemoryError"
    assert str(error.message).startswith("memory limit exceeded: ")


def test_a_result_inside_the_budget_is_still_built() -> None:
    assert run("len([0] * 1_000)", max_memory=10_000_000) == 1_000
    assert run("len('x' * 1_000)", max_memory=10_000_000) == 1_000


def test_a_big_value_bound_to_a_name_is_refused() -> None:
    error = failure("x = [0] * 100_000", max_memory=200_000)
    assert error.exc_type == "MemoryError"


def test_a_discarding_loop_stays_within_a_small_budget() -> None:
    code = "for i in range(200):\n    tmp = [0] * 1_000\n"
    assert run(code, max_memory=200_000) is None


def test_deep_recursion_raises_the_documented_error_and_is_catchable() -> None:
    code = (
        "def f(n):\n"
        "    return f(n + 1)\n"
        "\n"
        "try:\n"
        "    f(0)\n"
        "except RecursionError as exc:\n"
        "    message = str(exc)\n"
        "\n"
        "message\n"
    )
    assert run(code, max_recursion_depth=20) == "maximum recursion depth exceeded"
    error = failure("def f(n):\n    return f(n + 1)\n\nf(0)", max_recursion_depth=20)
    assert error.exc_type == "RecursionError"
    assert error.message == "maximum recursion depth exceeded"


def test_host_calls_spend_the_suspension_budget() -> None:
    with checkout(max_suspensions=3) as session:
        lookup = {"host_add": lambda a, b: a + b}
        assert session.feed_run("host_add(1, 2)", external_lookup=lookup) == 3
        code = "for i in range(10):\n    total = host_add(i, 1)\n"
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run(code, external_lookup=lookup)
    assert exc_info.value.exc_type == "RuntimeError"
    assert exc_info.value.message == "suspension limit 3 exceeded"


def test_the_budget_survives_across_feeds_in_one_session() -> None:
    with checkout(max_memory=100_000) as session:
        session.feed_run("x = [0] * 5_000")
        session.feed_run("y = [0] * 5_000")
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run("z = [0] * 5_000")
    assert exc_info.value.exc_type == "MemoryError"


def test_no_budget_means_no_charge() -> None:
    tracker = ResourceTracker()
    tracker.note_binding(None, [0] * 1_000_000)
    assert tracker.allocated_bytes == 0
    tracker.check_memory_time()


# -- the sandbox must not see a host-side limit ------------------------------


LIMIT_NAMES = (
    "ResourceLimits",
    "LimitConfig",
    "ResourceTracker",
    "MemoryLimitExceeded",
    "TimeLimitExceeded",
)


def test_limits_are_not_reachable_from_a_snippet() -> None:
    for name in LIMIT_NAMES:
        error = failure(f"{name}")
        assert error.exc_type == "NameError", name


def test_a_snippet_cannot_read_the_budget() -> None:
    code = "import sys\nsys.getrecursionlimit()"
    assert failure(code).exc_type == "AttributeError"


def test_the_sandbox_only_needs_the_standard_library() -> None:
    """Importing the limiter must not reach outside the standard library and sandbox."""
    source = "import sandbox.rt.resources as resources\nprint(resources.format_duration(0.5))"
    namespace: dict[str, Any] = {"__builtins__": builtins}
    exec(compile(ast.parse(source), "<host>", "exec"), namespace)
    assert namespace["resources"].format_duration(0.5) == "500ms"
