"""Serializable pause state, plus the terminal ``MontyComplete`` value.

The class shapes mirror ``pydantic_monty``: a ``FunctionSnapshot`` for an external or OS call, a
``NameLookupSnapshot`` for an undefined name, and a ``FutureSnapshot`` for async tasks. Capturing
and resuming a paused run is phase P3, so constructing a snapshot out of a run and resuming it
raise ``NotImplementedError`` here; the objects themselves are plain, JSON-serializable data so the
wire format can be pinned before the machinery lands.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from pymonty.errors import SourceRange

_PHASE = "phase P3 (sandbox boundaries: host pause/resume)"


def _not_yet(action: str) -> NotImplementedError:
    return NotImplementedError(f"{action} lands in {_PHASE}")


class _SnapshotBase:
    """Shared dump/round-trip plumbing: snapshots are plain serializable records."""

    kind = "snapshot"

    def to_dict(self) -> dict[str, Any]:
        raise NotImplementedError

    def dump(self) -> bytes:
        """Serialize this snapshot, so a paused run can be restored in a fresh session."""
        return json.dumps(self.to_dict(), sort_keys=True).encode()

    @classmethod
    def load(cls, state: bytes) -> Any:
        data = json.loads(state)
        if not isinstance(data, dict) or data.get("kind") != cls.kind:
            raise ValueError(f"not a {cls.__name__} dump")
        return cls._from_dict(data)

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> Any:
        raise NotImplementedError


@dataclass(frozen=True, slots=True)
class FunctionSnapshot(_SnapshotBase):
    """A suspended external or OS call, waiting for the host's answer."""

    kind = "function"

    call_id: int
    function_name: str
    args: tuple[Any, ...] = ()
    kwargs: dict[str, Any] = field(default_factory=dict)
    position: SourceRange | None = None
    is_os_function: bool = False
    is_async: bool = False
    script_name: str = "main.py"
    object_id: Any = None

    def resume(self, result: dict[str, Any]) -> Any:
        raise _not_yet("resuming a FunctionSnapshot")

    def resume_not_handled(self) -> Any:
        raise _not_yet("resume_not_handled")

    def resume_auto(self) -> Any:
        raise _not_yet("resume_auto")

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "call_id": self.call_id,
            "function_name": self.function_name,
            "args": list(self.args),
            "kwargs": self.kwargs,
            "position": None if self.position is None else self.position.dict(),
            "is_os_function": self.is_os_function,
            "is_async": self.is_async,
            "script_name": self.script_name,
        }

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> FunctionSnapshot:
        position = data.get("position")
        return cls(
            call_id=data["call_id"],
            function_name=data["function_name"],
            args=tuple(data.get("args") or ()),
            kwargs=dict(data.get("kwargs") or {}),
            position=None if position is None else SourceRange(**position),
            is_os_function=bool(data.get("is_os_function")),
            is_async=bool(data.get("is_async")),
            script_name=data.get("script_name", "main.py"),
        )

    def __repr__(self) -> str:
        return (
            f"FunctionSnapshot(call_id={self.call_id}, function_name={self.function_name!r}, "
            f"args={self.args!r}, kwargs={self.kwargs!r})"
        )


def _function_from_dict(cls: Any, data: dict[str, Any]) -> Any:
    position = data.get("position")
    return cls(
        call_id=data["call_id"],
        function_name=data["function_name"],
        args=tuple(data.get("args") or ()),
        kwargs=dict(data.get("kwargs") or {}),
        position=None if position is None else SourceRange(**position),
        is_os_function=bool(data.get("is_os_function")),
        script_name=data.get("script_name", "main.py"),
    )


@dataclass(frozen=True, slots=True)
class AsyncFunctionSnapshot(_SnapshotBase):
    """Async counterpart of :class:`FunctionSnapshot`; ``resume`` returns an awaitable."""

    kind = "async_function"

    call_id: int
    function_name: str
    args: tuple[Any, ...] = ()
    kwargs: dict[str, Any] = field(default_factory=dict)
    position: SourceRange | None = None
    is_os_function: bool = False
    is_async: bool = True
    script_name: str = "main.py"
    object_id: Any = None

    async def resume(self, result: dict[str, Any]) -> Any:
        raise _not_yet("resuming an AsyncFunctionSnapshot")

    async def resume_not_handled(self) -> Any:
        raise _not_yet("resume_not_handled")

    async def resume_auto(self) -> Any:
        raise _not_yet("resume_auto")

    to_dict = FunctionSnapshot.to_dict
    _from_dict = classmethod(lambda cls, data: _function_from_dict(cls, data))
    __repr__ = FunctionSnapshot.__repr__


@dataclass(frozen=True, slots=True)
class NameLookupSnapshot(_SnapshotBase):
    """Execution suspended on a name the sandbox does not define; the host may supply it."""

    kind = "name_lookup"

    variable_name: str
    position: SourceRange | None = None
    script_name: str = "main.py"
    object_id: Any = None

    def resume(self, value: Any) -> Any:
        raise _not_yet("resuming a NameLookupSnapshot")

    def resume_not_handled(self) -> Any:
        raise _not_yet("resume_not_handled")

    def resume_auto(self) -> Any:
        raise _not_yet("resume_auto")

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "variable_name": self.variable_name,
            "position": None if self.position is None else self.position.dict(),
            "script_name": self.script_name,
        }

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> NameLookupSnapshot:
        position = data.get("position")
        return cls(
            variable_name=data["variable_name"],
            position=None if position is None else SourceRange(**position),
            script_name=data.get("script_name", "main.py"),
        )

    def __repr__(self) -> str:
        return f"NameLookupSnapshot(variable_name={self.variable_name!r})"


@dataclass(frozen=True, slots=True)
class AsyncNameLookupSnapshot(NameLookupSnapshot):
    kind = "async_name_lookup"

    async def resume(self, value: Any) -> Any:
        raise _not_yet("resuming an AsyncNameLookupSnapshot")

    async def resume_not_handled(self) -> Any:
        raise _not_yet("resume_not_handled")

    async def resume_auto(self) -> Any:
        raise _not_yet("resume_auto")

    to_dict = NameLookupSnapshot.to_dict
    __repr__ = NameLookupSnapshot.__repr__


@dataclass(frozen=True, slots=True)
class FutureSnapshot(_SnapshotBase):
    """Every sandbox task is blocked on external futures; ``pending_call_ids`` names them."""

    kind = "future"

    pending_call_ids: tuple[int, ...] = ()
    position: SourceRange | None = None
    script_name: str = "main.py"

    def resume(self, results: dict[int, Any]) -> Any:
        raise _not_yet("resuming a FutureSnapshot")

    def resume_auto(self) -> Any:
        raise _not_yet("resume_auto")

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "pending_call_ids": list(self.pending_call_ids),
            "position": None if self.position is None else self.position.dict(),
            "script_name": self.script_name,
        }

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> FutureSnapshot:
        position = data.get("position")
        return cls(
            pending_call_ids=tuple(data.get("pending_call_ids") or ()),
            position=None if position is None else SourceRange(**position),
            script_name=data.get("script_name", "main.py"),
        )

    def __repr__(self) -> str:
        return f"FutureSnapshot(pending_call_ids={list(self.pending_call_ids)!r})"


@dataclass(frozen=True, slots=True)
class AsyncFutureSnapshot(FutureSnapshot):
    kind = "async_future"

    async def resume(self, results: dict[int, Any]) -> Any:
        raise _not_yet("resuming an AsyncFutureSnapshot")

    async def resume_auto(self) -> Any:
        raise _not_yet("resume_auto")

    to_dict = FutureSnapshot.to_dict
    __repr__ = FutureSnapshot.__repr__


class MontyComplete:
    """The result of a completed run; ``.output`` converts the sandbox value to a host object."""

    """The result of a completed run; ``.output`` converts the sandbox value to a host object."""

    __slots__ = ("_value",)

    def __init__(self, value: Any) -> None:
        self._value = value

    @property
    def output(self) -> Any:
        from pymonty.convert import export_value

        return export_value(self._value)

    def __repr__(self) -> str:
        return f"MontyComplete(output={self.output!r})"
