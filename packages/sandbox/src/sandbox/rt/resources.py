"""Resource accounting: the budgets ``ResourceLimits`` configures, and their errors.

This mirrors ``monty_types::ResourceTracker`` (``crates/monty-types/src/resource.rs``): one clock
runs only while the interpreter executes, two nested windows read it (a *feed* that spans a
snippet's turns and a *turn* that restarts whenever the host hands control back), and a live memory
ledger is compared against ``max_memory``. Monty's ledger is the worker's allocator; a pure-Python
evaluator has none, so the ledger here is an *estimate* — see :meth:`ResourceTracker.charge` — and
operations that can size their result up front preflight it through
:meth:`ResourceTracker.check_repeat_size` instead of allocating first.

Every error is a :class:`ResourceError` carrying the exception CPython-visible name Monty uses and
whether sandbox code may catch it (``docs/resource-limits.md``: "Sandbox code cannot catch memory
or time limit errors", while ``RecursionError`` stays catchable).
"""

from __future__ import annotations

import gc
import sys
import time
from typing import Any

from sandbox.rt.exceptions import EXCEPTION_CLASSES, MontyExit

#: Estimated result size, in bytes, above which an operation must preflight it against the memory
#: budget instead of allocating first (``LARGE_RESULT_THRESHOLD``).
LARGE_RESULT_THRESHOLD = 100_000

#: Items a native loop processes between two clock reads (``LOOP_CHECK_INTERVAL``).
LOOP_CHECK_INTERVAL = 64

DEFAULT_MAX_RECURSION_DEPTH = 1000
DEFAULT_GC_INTERVAL = 100_000
DEFAULT_MAX_SUSPENSIONS = 1000

#: Seconds to nanoseconds, for :func:`format_duration`.
_NANOS = 1_000_000_000

_TIME_UNITS = ((_NANOS, "s", 9), (1_000_000, "ms", 6), (1_000, "µs", 3))


def format_duration(seconds: float) -> str:
    """A duration as Rust's ``{:?}`` renders it, which is how Monty words its time errors.

    ``1.5`` reads ``1.5s``, ``0.12`` reads ``120ms``, ``0.00012`` reads ``120µs`` and a whole
    second drops its fraction, so ``feed time limit exceeded: 1.5s > 1s`` reads as the reference
    does.
    """
    nanos = max(0, round(seconds * _NANOS))
    for size, suffix, width in _TIME_UNITS:
        if nanos >= size:
            whole, remainder = divmod(nanos, size)
            if not remainder:
                return f"{whole}{suffix}"
            fraction = str(remainder).rjust(width, "0").rstrip("0")
            return f"{whole}.{fraction}{suffix}"
    return f"{nanos}ns"


class ResourceError(Exception):
    """A budget the interpreter enforced, translated to the sandbox exception Monty raises."""

    #: The CPython exception name the sandbox sees.
    exc_name = "RuntimeError"
    #: Whether sandbox ``try``/``except`` and ``with`` may intercept it.
    catchable = False

    def message(self) -> str:
        raise NotImplementedError

    def to_exit(self) -> MontyExit:
        """The ``MontyExit`` carrying this error into sandbox code."""
        cls = EXCEPTION_CLASSES[self.exc_name]
        return MontyExit(cls(self.message()), uncatchable=not self.catchable)

    def __str__(self) -> str:
        return self.message()


class TimeLimitExceeded(ResourceError):
    """One of the two execution-time budgets ran out; ``scope`` says which."""

    exc_name = "TimeoutError"

    def __init__(self, scope: str, limit: float, elapsed: float) -> None:
        self.scope = scope
        self.limit = limit
        self.elapsed = elapsed
        super().__init__(scope, limit, elapsed)

    def message(self) -> str:
        return (
            f"{self.scope} time limit exceeded: "
            f"{format_duration(self.elapsed)} > {format_duration(self.limit)}"
        )


class MemoryLimitExceeded(ResourceError):
    """The estimated live bytes crossed ``max_memory``."""

    exc_name = "MemoryError"

    def __init__(self, limit: int, used: int) -> None:
        self.limit = limit
        self.used = used
        super().__init__(limit, used)

    def message(self) -> str:
        return f"memory limit exceeded: {self.used} bytes > {self.limit} bytes"


class RecursionDepthExceeded(ResourceError):
    """A call nested past ``max_recursion_depth`` — the one catchable budget, as in CPython."""

    exc_name = "RecursionError"
    catchable = True

    def __init__(self, limit: int, depth: int) -> None:
        self.limit = limit
        self.depth = depth
        super().__init__(limit, depth)

    def message(self) -> str:
        return "maximum recursion depth exceeded"


class SuspensionLimitExceeded(ResourceError):
    """A host round trip past ``max_suspensions``; it never reaches the host."""

    exc_name = "RuntimeError"

    def __init__(self, limit: int) -> None:
        self.limit = limit
        super().__init__(limit)

    def message(self) -> str:
        return f"suspension limit {self.limit} exceeded"


class SleepLimitExceeded(ResourceError):
    """Cumulative sleep past ``max_total_sleep_secs``, counting the refused sleep."""

    exc_name = "TimeoutError"

    def __init__(self, limit: float, total: float) -> None:
        self.limit = limit
        self.total = total
        super().__init__(limit, total)

    def message(self) -> str:
        return (
            f"sleep limit exceeded: {format_duration(self.total)} > {format_duration(self.limit)}"
        )


def _wall_clock() -> float:
    return time.perf_counter()


def _cpu_clock() -> float:
    """Thread CPU time where the host offers it, as ``ExecutionClock::Cpu`` asks."""
    thread_time = getattr(time, "thread_time", None)
    return _wall_clock() if thread_time is None else thread_time()


def _wall_clock_available() -> bool:
    return True


def _cpu_clock_available() -> bool:
    return hasattr(time, "thread_time") and sys.platform.startswith("linux")


#: ``ExecutionClock`` name -> (reading, available) pair, mirroring ``monty_types::ExecutionClock``.
CLOCKS: dict[str, tuple[Any, Any]] = {
    "wall": (_wall_clock, _wall_clock_available),
    "cpu": (_cpu_clock, _cpu_clock_available),
}


class ResourceTracker:
    """The session's live budgets: execution windows, memory ledger and suspension count.

    A session keeps one tracker for its whole life, so ``max_suspensions`` and the execution-time
    total accumulate across feeds while the *feed* and *turn* windows reset. ``limits`` may be
    replaced through :meth:`tighten_limits`, which never relaxes a budget.
    """

    def __init__(self, limits: Any = None, *, clock: str = "wall", now: Any = None) -> None:
        if limits is None:
            from sandbox.limits import ResourceLimits

            limits = ResourceLimits()
        self.limits = limits
        self.clock = clock if clock in CLOCKS else "wall"
        self._read_clock, self._clock_available = CLOCKS[self.clock]
        if now is not None:  # a deterministic clock, for tests and replays
            self._read_clock = now
        self.total_execution_time = 0.0
        self.feed_execution_time = 0.0
        self.turn_execution_time = 0.0
        self.running_since: float | None = None
        self.allocated_bytes = 0
        self.suspensions = 0
        self.sleep_seconds = 0.0
        self.allocations = 0
        self.cycle_candidates = 0

    # -- configuration
    @property
    def max_recursion_depth(self) -> int:
        return self.limits.max_recursion_depth

    @property
    def max_suspensions(self) -> int:
        return self.limits.max_suspensions

    @property
    def max_memory(self) -> int | None:
        return self.limits.max_memory

    @property
    def max_feed_duration(self) -> float | None:
        return self.limits.max_feed_duration

    @property
    def max_turn_duration(self) -> float | None:
        return self.limits.max_turn_duration

    @property
    def max_total_sleep(self) -> float | None:
        return self.limits.max_total_sleep

    def has_time_limit(self) -> bool:
        return self.max_feed_duration is not None or self.max_turn_duration is not None

    def has_memory_time_limit(self) -> bool:
        return self.max_memory is not None or self.has_time_limit()

    def tighten_limits(self, ceiling: Any) -> None:
        """Cap these budgets by another ``ResourceLimits`` without resetting consumption."""
        self.limits = self.limits.tightened(ceiling)

    def set_max_feed_duration(self, seconds: float) -> None:
        self.limits.max_feed_duration = seconds
        self.on_feed_start()

    def set_max_turn_duration(self, seconds: float) -> None:
        self.limits.max_turn_duration = seconds
        self.on_turn_start()

    # -- execution windows
    def _running_window(self) -> float:
        """How long execution has been running since the window opened, or zero when suspended.

        Read once per check so both budgets compare against one clock reading.
        """
        if self.running_since is None:
            return 0.0
        return self._read_clock() - self.running_since

    def on_execution_start(self) -> None:
        """The host handed control to the interpreter: start charging execution time."""
        self.running_since = self._read_clock()

    def on_execution_stop(self) -> None:
        """The interpreter stopped — finished, raised, or suspended on the host."""
        if self.running_since is None:
            return
        window = self._running_window()
        self.running_since = None
        self.total_execution_time += window
        self.feed_execution_time += window
        self.turn_execution_time += window

    def on_feed_start(self) -> None:
        """A new feed opens both budgets; its turns are counted inside it."""
        self.feed_execution_time = 0.0
        self.on_turn_start()

    def on_turn_start(self) -> None:
        """The host resumed the interpreter: the per-turn budget starts again."""
        self.turn_execution_time = 0.0

    def elapsed(self) -> float:
        return self.total_execution_time + self._running_window()

    def feed_elapsed(self) -> float:
        return self.feed_execution_time + self._running_window()

    def turn_elapsed(self) -> float:
        return self.turn_execution_time + self._running_window()

    # -- time
    def check_time(self) -> None:
        """Both duration budgets; the feed one is tested first, as the reference does."""
        if not self.has_time_limit():
            return
        running = self._running_window()
        feed = self.feed_execution_time + running
        _check_budget("feed", self.max_feed_duration, feed)
        turn = self.turn_execution_time + running
        _check_budget("turn", self.max_turn_duration, turn)

    def check_time_every(self, index: int) -> None:
        """A clock read once per :data:`LOOP_CHECK_INTERVAL` items, free in between."""
        if index % LOOP_CHECK_INTERVAL == LOOP_CHECK_INTERVAL - 1:
            self.check_time()

    # -- memory
    def check_allocation(self, additional: int) -> None:
        """Preflight one allocation of ``additional`` bytes against the memory budget."""
        limit = self.max_memory
        if limit is None:
            return
        used = self.allocated_bytes + additional
        if used > limit:
            raise MemoryLimitExceeded(limit, used)

    def check_pending_allocation(self, additional: int) -> None:
        if additional:
            self.check_allocation(additional)

    @staticmethod
    def growth_bytes(length: int, capacity: int, item_size: int) -> int:
        """The bytes a push onto a full buffer allocates, as ``Vec``'s doubling does."""
        if length < capacity:
            return 0
        minimum = 8 if item_size == 1 else (4 if item_size <= 1024 else 1)
        new_capacity = max(capacity * 2, length + 1, minimum)
        return (new_capacity - capacity) * item_size

    def check_growth(self, length: int, capacity: int, item_size: int) -> None:
        self.check_pending_allocation(self.growth_bytes(length, capacity, item_size))

    def check_estimated_size(self, estimated_bytes: int) -> None:
        """Preflight a result big enough for the estimate to be worth making."""
        if estimated_bytes > LARGE_RESULT_THRESHOLD:
            self.check_allocation(estimated_bytes)

    def check_large_result(self, estimated_bytes: int) -> None:
        self.check_allocation(estimated_bytes)

    def check_repeat_size(self, item_size: int, count: int) -> None:
        """``item * count``: the result is ``item_size * count`` bytes, before it exists."""
        self.check_estimated_size(max(0, item_size) * max(0, count))

    def check_pow_size(self, base_bits: int, exponent: int) -> None:
        """``base ** exponent`` has about ``base_bits * exponent`` bits.

        Repeated squaring holds old and new base and accumulator at once, hence the 4x, and a base
        of 0, 1 or -1 stays small however large the exponent is — both from ``check_pow_size``.
        """
        if base_bits <= 1 or exponent <= 0:
            return
        self.check_estimated_size(bits_to_bytes(base_bits * exponent) * 4)

    def check_lshift_size(self, value_bits: int, shift: int) -> None:
        """``value << shift`` has about ``value_bits + shift`` bits; zero shifts stay zero."""
        if value_bits == 0 or shift <= 0:
            return
        self.check_estimated_size(bits_to_bytes(value_bits + shift))

    def check_mult_size(self, left_bits: int, right_bits: int) -> None:
        """A product of two integers has at most ``left_bits + right_bits`` bits."""
        if left_bits <= 0 or right_bits <= 0:
            return
        self.check_estimated_size(bits_to_bytes(left_bits + right_bits))

    def charge(self, size: int) -> None:
        """Add a value the sandbox just created to the estimated live total."""
        if size <= 0:
            return
        self.allocated_bytes += size
        limit = self.max_memory
        if limit is not None and self.allocated_bytes > limit:
            raise MemoryLimitExceeded(limit, self.allocated_bytes)

    def note_binding(self, previous: Any, value: Any) -> None:
        """Keep the ledger in step with the bytes one name holds, charging only the difference.

        A binding is the only place a sandbox value stays live, so swapping a name's contents for a
        bigger or smaller value is exactly the delta Monty's allocator would see — and a loop that
        builds and discards a value costs nothing, which a running total would wrongly charge.
        """
        if self.max_memory is None:  # nothing to account against, and measuring costs work
            return
        self.allocated_bytes += estimate_size(value) - estimate_size(previous)
        if self.allocated_bytes < 0:
            self.allocated_bytes = 0
        limit = self.max_memory
        if limit is not None and self.allocated_bytes > limit:
            raise MemoryLimitExceeded(limit, self.allocated_bytes)

    def release(self, size: int) -> None:
        self.allocated_bytes -= min(size, self.allocated_bytes)

    def check_memory_time(self) -> None:
        """Memory first, then time — the order ``check_memory_time`` uses."""
        limit = self.max_memory
        if limit is not None and self.allocated_bytes > limit:
            raise MemoryLimitExceeded(limit, self.allocated_bytes)
        self.check_time()

    def check_memory_time_every(self, index: int) -> None:
        if index % LOOP_CHECK_INTERVAL == LOOP_CHECK_INTERVAL - 1:
            self.check_memory_time()

    def note_allocation(self, cycles: bool = True) -> None:
        """Count one sandbox allocation, collecting first when ``gc_interval`` has passed."""
        self.allocations += 1
        if not cycles:
            return
        self.cycle_candidates += 1
        if self.collection_due():
            self.collect()

    def collection_due(self) -> bool:
        """Whether ``gc_interval`` allocations have passed since the last collection."""
        interval = self.limits.gc_interval or DEFAULT_GC_INTERVAL
        return self.cycle_candidates >= interval

    def collect(self) -> None:
        """Run one collection of the host's cycle collector.

        Monty schedules its own heap's collector; a sandbox value graph is made of host objects and
        :class:`~sandbox.rt.classes.SandboxInstance` cycles are only reclaimed by the host's
        collector, so this is where that interval lands. The call is opaque — it neither reads nor
        returns sandbox data — so it cannot leak host access.
        """
        self.cycle_candidates = 0
        gc.collect()

    # -- recursion
    def check_recursion_depth(self, depth: int) -> None:
        """Before pushing a frame: ``depth`` is the call stack depth *before* the push."""
        limit = self.max_recursion_depth
        if depth >= limit:
            raise RecursionDepthExceeded(limit, depth + 1)

    def recursion_error(self, caller: Any = None) -> MontyExit:
        """The ``RecursionError`` for the current depth, with the caller's traceback entry."""
        error = RecursionDepthExceeded(self.max_recursion_depth, self.max_recursion_depth + 1)
        entries = [caller.entry()] if caller is not None else []
        return MontyExit(EXCEPTION_CLASSES["RecursionError"](error.message()), entries)

    # -- suspensions and sleep
    def check_suspension(self) -> None:
        """One more host round trip; past ``max_suspensions`` it never reaches the host."""
        self.suspensions += 1
        if self.suspensions > self.max_suspensions:
            raise SuspensionLimitExceeded(self.max_suspensions)

    def sandbox_sleep(self, seconds: float) -> None:
        """Count a sleep against ``max_total_sleep_secs`` without charging execution time.

        The reference charges the sleep's capped duration before waiting, so a refused sleep is
        included in the reported total.
        """
        self.sleep_seconds += max(0.0, seconds)
        limit = self.max_total_sleep
        if limit is not None and self.sleep_seconds > limit:
            raise SleepLimitExceeded(limit, self.sleep_seconds)


def _check_budget(scope: str, limit: float | None, elapsed: float) -> None:
    if limit is not None and elapsed > limit:
        raise TimeLimitExceeded(scope, limit, elapsed)


def bits_to_bytes(bits: int) -> int:
    """Estimated bytes an integer of ``bits`` significant bits needs, saturating on overflow."""
    return (bits + 7) // 8


#: Bytes charged for a value with no cheaper rule: a CPython scalar's header plus a pointer.
_SCALAR_BYTES = 32
#: Container header sizes, and per-item overhead, following CPython's object layouts closely
#: enough that a budget in megabytes means what a reader expects.
_LIST_HEADER, _LIST_ITEM = 56, 8
_DICT_HEADER, _DICT_ITEM = 64, 40
_SET_HEADER, _SET_ITEM = 64, 48
_STR_HEADER, _BYTES_HEADER = 49, 33
#: Values visited before the estimate gives up; past this it is already over any sane budget.
_VISIT_LIMIT = 200_000


def estimate_size(value: Any, limit: int = LARGE_RESULT_THRESHOLD) -> int:
    """An approximation of the bytes ``value`` keeps alive, stopping once it passes ``limit``.

    Monty measures its allocator; a sandbox value is a host object and its true cost lives in the
    host's own bookkeeping, so this walks the reachable graph and sizes each node the way CPython
    does. Exactness is unnecessary: the result only ever decides whether a budget is crossed, and
    every caller stops as soon as it clearly is.
    """
    from sandbox.rt.classes import SandboxInstance

    total = 0
    seen: set[int] = set()
    stack: list[Any] = [value]
    while stack:
        item = stack.pop()
        # One charge per object, as CPython holds one object however many names and slots reach
        # it: `[0] * n` is n pointers to the same small int, not n integers.
        if id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, str):
            total += _STR_HEADER + len(item)
        elif isinstance(item, bytes | bytearray):
            total += _BYTES_HEADER + len(item)
        elif isinstance(item, list | tuple):
            total += _LIST_HEADER + _LIST_ITEM * len(item)
            stack.extend(item)
        elif isinstance(item, dict):
            total += _DICT_HEADER + _DICT_ITEM * len(item)
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, set | frozenset):
            total += _SET_HEADER + _SET_ITEM * len(item)
            stack.extend(item)
        elif isinstance(item, SandboxInstance):
            total += _DICT_HEADER + _DICT_ITEM * len(item.attrs)
            stack.extend(item.attrs.values())
        else:
            total += _SCALAR_BYTES
        if total > limit or len(seen) > _VISIT_LIMIT:
            return total
    return total
