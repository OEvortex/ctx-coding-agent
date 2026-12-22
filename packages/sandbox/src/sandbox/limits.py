"""Resource-limit configuration.

Mirrors ``monty_types::ResourceLimits`` (``crates/monty-types/src/resource.rs``) and the Python
binding's ``limits=`` dict: the same seven keys, the same defaults, and the same validation
messages. Every budget is optional except recursion depth and the suspension count, which are
always bounded — unbounded recursion would overflow the host stack and unbounded suspensions would
let a snippet loop on host calls.

Enforcement lives in :mod:`sandbox.rt.resources`; this module only describes what a session was
asked to enforce.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sandbox.rt.resources import (
    DEFAULT_GC_INTERVAL,
    DEFAULT_MAX_RECURSION_DEPTH,
    DEFAULT_MAX_SUSPENSIONS,
)

_KEYS = (
    "max_feed_duration_secs",
    "max_turn_duration_secs",
    "max_memory",
    "gc_interval",
    "max_recursion_depth",
    "max_suspensions",
    "max_total_sleep_secs",
)

_SECONDS_KEYS = frozenset(
    {"max_feed_duration_secs", "max_turn_duration_secs", "max_total_sleep_secs"}
)
_INT_KEYS = frozenset({"max_memory", "gc_interval", "max_recursion_depth", "max_suspensions"})

__all__ = [
    "DEFAULT_GC_INTERVAL",
    "DEFAULT_MAX_RECURSION_DEPTH",
    "DEFAULT_MAX_SUSPENSIONS",
    "LimitConfig",
    "ResourceLimits",
]


@dataclass
class ResourceLimits:
    """What a session enforces: Monty's field names, with Monty's defaults."""

    max_feed_duration: float | None = None
    max_turn_duration: float | None = None
    max_memory: int | None = None
    gc_interval: int | None = None
    max_recursion_depth: int = DEFAULT_MAX_RECURSION_DEPTH
    max_suspensions: int = DEFAULT_MAX_SUSPENSIONS
    max_total_sleep: float | None = None

    def tightened(self, ceiling: ResourceLimits) -> ResourceLimits:
        """This session's budgets capped by ``ceiling``: a restore never relaxes a limit."""
        return ResourceLimits(
            max_feed_duration=_tighter(self.max_feed_duration, ceiling.max_feed_duration),
            max_turn_duration=_tighter(self.max_turn_duration, ceiling.max_turn_duration),
            max_memory=_tighter(self.max_memory, ceiling.max_memory),
            gc_interval=_tighter_gc(self.gc_interval, ceiling.gc_interval),
            max_recursion_depth=min(self.max_recursion_depth, ceiling.max_recursion_depth),
            max_suspensions=min(self.max_suspensions, ceiling.max_suspensions),
            max_total_sleep=_tighter(self.max_total_sleep, ceiling.max_total_sleep),
        )


def _tighter(existing: Any, ceiling: Any) -> Any:
    if existing is None:
        return ceiling
    if ceiling is None:
        return existing
    return min(existing, ceiling)


def _tighter_gc(existing: int | None, ceiling: int | None) -> int | None:
    if existing is None and ceiling is None:
        return None
    effective = min(existing or DEFAULT_GC_INTERVAL, ceiling or DEFAULT_GC_INTERVAL)
    return effective


@dataclass(slots=True)
class LimitConfig:
    """A validated ``limits=`` mapping, as :class:`~sandbox.api.MontySession` keeps it."""

    values: dict[str, Any] = field(default_factory=dict)

    @property
    def max_recursion_depth(self) -> int:
        value = self.values.get("max_recursion_depth")
        return DEFAULT_MAX_RECURSION_DEPTH if value is None else int(value)

    @property
    def max_suspensions(self) -> int:
        value = self.values.get("max_suspensions")
        return DEFAULT_MAX_SUSPENSIONS if value is None else int(value)

    def as_limits(self) -> ResourceLimits:
        """The dataclass the tracker reads."""
        return ResourceLimits(
            max_feed_duration=self.values.get("max_feed_duration_secs"),
            max_turn_duration=self.values.get("max_turn_duration_secs"),
            max_memory=self.values.get("max_memory"),
            gc_interval=self.values.get("gc_interval"),
            max_recursion_depth=self.max_recursion_depth,
            max_suspensions=self.max_suspensions,
            max_total_sleep=self.values.get("max_total_sleep_secs"),
        )

    def tracker(self, *, clock: str = "wall") -> Any:
        """A fresh tracker for a session checked out with these limits."""
        from sandbox.rt.resources import ResourceTracker

        return ResourceTracker(self.as_limits(), clock=clock)

    @classmethod
    def from_mapping(cls, mapping: object) -> LimitConfig:
        if mapping is None:
            return cls()
        if isinstance(mapping, ResourceLimits):
            return cls(_values_of(mapping))
        if not isinstance(mapping, dict):
            raise TypeError(f"limits must be a dict or None, not {type(mapping).__name__}")
        values: dict[str, Any] = {}
        for key, value in mapping.items():
            if key not in _KEYS:
                accepted = ", ".join(repr(name) for name in _KEYS)
                raise ValueError(f"unknown limits key {key!r}; accepted keys are {accepted}")
            if value is None:
                continue
            if key in _SECONDS_KEYS:
                if not isinstance(value, int | float) or isinstance(value, bool):
                    raise TypeError(f"{key} must be a number")
                if value < 0 or value != value:
                    raise ValueError(f"{key} must be a non-negative number of seconds")
            elif key in _INT_KEYS and (not isinstance(value, int) or isinstance(value, bool)):
                raise TypeError(f"{key} must be an int")
            values[key] = value
        return cls(values)


def _values_of(limits: ResourceLimits) -> dict[str, Any]:
    values: dict[str, Any] = {
        "max_recursion_depth": limits.max_recursion_depth,
        "max_suspensions": limits.max_suspensions,
    }
    for key, value in (
        ("max_feed_duration_secs", limits.max_feed_duration),
        ("max_turn_duration_secs", limits.max_turn_duration),
        ("max_memory", limits.max_memory),
        ("gc_interval", limits.gc_interval),
        ("max_total_sleep_secs", limits.max_total_sleep),
    ):
        if value is not None:
            values[key] = value
    return values
