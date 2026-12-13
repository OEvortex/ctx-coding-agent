"""Permission modes for vx.

Two modes decide how tool calls are handled, and both are enforced by the
harness: ``ask`` writes ``permissions.mode: prompt`` into ctx config, so
``ctx.core.permissions`` prompts before a mutating tool runs, and ``auto``
writes ``auto``. This module only holds the mode the UI is showing and the
vocabulary to switch it -- there is no second gate here, because a gate that
nothing consults reads as enforcement and is not.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class PermissionMode(Enum):
    ask = "ask"
    auto = "auto"


@dataclass(frozen=True)
class ModeSpec:
    """One permission mode: id, display name, and description."""

    id: str
    name: str
    description: str = ""
    permission_mode: PermissionMode = PermissionMode.ask


#: The two built-in modes.
BUILTIN_MODES: list[ModeSpec] = [
    ModeSpec(
        id="ask",
        name="Ask",
        description="Confirm each action before it runs",
        permission_mode=PermissionMode.ask,
    ),
    ModeSpec(
        id="auto",
        name="Auto",
        description="Bypass all checks — everything runs freely",
        permission_mode=PermissionMode.auto,
    ),
]

DEFAULT_MODE = "auto"


class PermissionRuntime:
    """The session's permission mode."""

    def __init__(self) -> None:
        self._mode: str = DEFAULT_MODE

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def permission_mode(self) -> PermissionMode:
        spec = mode_spec(self._mode)
        return spec.permission_mode if spec else PermissionMode.ask

    def set_mode(self, mode_id: str) -> bool:
        """Change mode for the current session. Returns ``False`` if invalid."""
        if mode_spec(mode_id) is None:
            return False
        self._mode = mode_id
        return True

    def reset(self) -> None:
        """Back to ``ask``, the mode that actually asks before it writes."""
        self._mode = "ask"


def mode_spec(mode_id: str) -> ModeSpec | None:
    """Look up a mode by id."""
    for spec in BUILTIN_MODES:
        if spec.id == mode_id:
            return spec
    return None
