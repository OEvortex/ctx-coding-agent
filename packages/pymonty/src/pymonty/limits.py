"""Resource-limit configuration.

The ``limits=`` dict a session accepts is validated here with the same keys and messages as the
Rust binding. *Enforcement* of the budgets is phase P3; ``max_recursion_depth`` is honoured today
because the evaluator keeps its own call depth.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

_KEYS = (
    "max_feed_duration_secs",
    "max_turn_duration_secs",
    "max_memory",
    "gc_interval",
    "max_recursion_depth",
    "max_suspensions",
    "max_total_sleep_secs",
)

DEFAULT_MAX_RECURSION_DEPTH = 1000


@dataclass(slots=True)
class LimitConfig:
    """A validated ``limits=`` mapping."""

    values: dict[str, Any] = field(default_factory=dict)

    @property
    def max_recursion_depth(self) -> int:
        value = self.values.get("max_recursion_depth")
        return DEFAULT_MAX_RECURSION_DEPTH if value is None else int(value)

    @classmethod
    def from_mapping(cls, mapping: object) -> LimitConfig:
        if mapping is None:
            return cls()
        if not isinstance(mapping, dict):
            raise TypeError(f"limits must be a dict or None, not {type(mapping).__name__}")
        values: dict[str, Any] = {}
        for key, value in mapping.items():
            if key not in _KEYS:
                accepted = ", ".join(repr(name) for name in _KEYS)
                raise ValueError(f"unknown limits key {key!r}; accepted keys are {accepted}")
            if value is None:
                continue
            if key in ("max_feed_duration_secs", "max_turn_duration_secs", "max_total_sleep_secs"):
                if not isinstance(value, int | float) or isinstance(value, bool):
                    raise TypeError(f"{key} must be a number")
                if value < 0 or value != value:
                    raise ValueError(f"{key} must be a non-negative number of seconds")
            elif key in (
                "max_memory",
                "gc_interval",
                "max_recursion_depth",
                "max_suspensions",
            ) and (not isinstance(value, int) or isinstance(value, bool)):
                raise TypeError(f"{key} must be an int")
            values[key] = value
        return cls(values)


class ResourceLimits(dict):
    """A ``limits=`` mapping that validates its keys, like ``ResourceLimits``."""

    """A ``limits=`` mapping that validates its keys, like ``ResourceLimits``."""

    def __setitem__(self, key: str, value: Any) -> None:
        if key not in _KEYS:
            accepted = ", ".join(repr(name) for name in _KEYS)
            raise ValueError(f"unknown limits key {key!r}; accepted keys are {accepted}")
        super().__setitem__(key, value)
