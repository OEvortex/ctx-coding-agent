"""A persistent namespace: the cell model behind a conversation-scoped ``run_python``.

A :class:`Session` holds one :class:`~sandbox.interp.Interpreter` and one
:class:`~sandbox.interp.Env` for as long as a conversation lasts, so a name defined in one
call is still there in the next::

    session = Session(Sandbox(tools={"search": async_search}))
    await session.run("rows = [1, 2, 3]")
    await session.run("len(rows)")           # 3

Everything that belongs to one run — steps, tool calls, deadline, printed output, the value
of the last expression — is reset exactly as :meth:`sandbox.Sandbox.run` starts a fresh
interpreter, so the budgets keep their per-run meaning. Every call records a :class:`Cell`
so a caller can see what it may reuse, and a namespace that grows past
``max_namespace_bytes`` is trimmed (largest plain values first) instead of raising.
"""

from __future__ import annotations

import contextlib
import inspect
import sys
import time
from collections.abc import Sized
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from sandbox import _drive, _parser
from sandbox.errors import (
    Raised,
    SandboxError,
    SandboxRuntimeError,
    SandboxSyntaxError,
    SyntaxIssue,
)
from sandbox.interp import BoundMethod, Builtin, Class, Env, Function, Interpreter, Module, Tool
from sandbox.modules import bind_dynamic

if TYPE_CHECKING:
    from sandbox import Sandbox

__all__ = ["Cell", "Session"]

PREVIEW_CHARS = 80
HISTORY_CHARS = 2_000
LISTED_NAMES = 6
_CONTAINERS = (str, bytes, bytearray, list, tuple, dict, set, frozenset)
_CALLABLES = (Builtin, BoundMethod, Class, Function)
_CANDIDATE_CAP = 64 * 1024 * 1024


@dataclass(slots=True)
class Cell:
    """One call into the session, as the transcript of a notebook would keep it."""

    id: int
    code: str
    status: str
    error: str
    value_preview: str
    added: list[str]
    changed: list[str]
    duration_ms: int


class Session:
    """One interpreter, one namespace, many runs."""

    def __init__(
        self, sandbox: Sandbox, *, max_namespace_bytes: int = 24_000_000, max_cells: int = 200
    ) -> None:
        self.sandbox = sandbox
        self.max_namespace_bytes = max_namespace_bytes
        self.max_cells = max_cells
        self.interp = Interpreter(sandbox)
        self.env = Env()
        self.env.vars.update(self.interp.builtins)
        self._builtins = set(self.env.vars)
        self.sandbox.import_module("math")
        bind_dynamic(getattr(sandbox, "_modules", None) or {}, self.interp)
        self._cells: list[Cell] = []
        self._next_id = 1
        self._evicted: list[str] = []
        self._last_error = ""

    # -- running ----------------------------------------------------------
    async def run(self, code: str) -> Any:
        """Run ``code`` against the session namespace; return its last expression's value."""
        interp = self.interp
        interp.steps = 0
        interp.tool_calls = 0
        interp.deadline = time.monotonic() + self.sandbox.limits.seconds
        interp.output = []
        interp.output_bytes = 0
        interp.last_value = None
        self.sandbox.abort = False
        self._last_error = ""
        before = dict(self.env.vars)
        started = time.perf_counter()
        try:
            program = self._parse(code)
            gen = interp.run(program, self.env)
            try:
                await _drive(interp, gen)
            finally:
                with contextlib.suppress(Exception):
                    gen.close()
        except SandboxError as exc:
            self._fail(code, before, started, exc)
            raise
        except Raised as raised:
            failure = SandboxRuntimeError(raised.exc_type, raised.message, frames=raised.frames)
            self._fail(code, before, started, failure)
            raise failure from None
        value = interp.last_value
        self._record(code, "ok", "", value, before, started)
        return value

    def stop(self) -> None:
        """Ask the running program to stop at its next step.

        Cooperative and safe from another thread: the interpreter reads the flag with
        its deadline, so a program that is spinning in a loop stops instead of holding
        the session until its clock runs out.
        """
        self.sandbox.abort = True

    def rebind(self, tools: dict[str, Any]) -> list[str]:
        """Replace the host tools the namespace exposes, keeping every user name.

        Returns the tool names that left the namespace. A user name that shadows a tool
        keeps shadowing it, and a dropped tool never removes user data.
        """
        previous = dict(self.sandbox.tools)
        fresh: dict[str, Tool] = {}
        for name, fn in tools.items():
            if not name.isidentifier():
                raise ValueError(f"tool name {name!r} is not a valid identifier")
            is_async = inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(
                type(fn).__call__
            )
            fresh[name] = Tool(name, fn, is_async)
        self.sandbox.tools = fresh
        self.interp.tools = fresh
        removed: list[str] = []
        for name, tool in previous.items():
            if name in fresh:
                continue
            if self.env.vars.get(name) is tool:
                self.env.vars.pop(name)
            self._builtins.discard(name)
            self.interp.builtins.pop(name, None)
            removed.append(name)
        for name, tool in fresh.items():
            if name in self._builtins or name not in self.env.vars:
                self.env.vars[name] = tool
                self._builtins.add(name)
            self.interp.builtins[name] = tool
        return removed

    def reset(self) -> list[str]:
        """Forget every user name; return the names that were dropped."""
        dropped = self.names()
        for name in dropped:
            self.env.vars.pop(name, None)
        return dropped

    def drop(self, *names: str) -> list[str]:
        """Forget the named user names that exist; builtins and tools are never dropped."""
        dropped: list[str] = []
        for name in names:
            if name in self._builtins or name not in self.env.vars:
                continue
            self.env.vars.pop(name)
            dropped.append(name)
        return dropped

    # -- inspection -------------------------------------------------------
    def names(self) -> list[str]:
        """Every user name in the session namespace, sorted, builtins excluded."""
        return sorted(name for name in self.env.vars if name not in self._builtins)

    def modules(self) -> list[str]:
        """The aliases that currently refer to an imported module, sorted."""
        return sorted(name for name in self.names() if isinstance(self.env.vars[name], Module))

    def namespace(self) -> dict[str, object]:
        """A shallow copy of the user names and their values."""
        return {name: self.env.vars[name] for name in self.names()}

    def cells(self) -> list[Cell]:
        """The recorded calls, oldest first, newest last."""
        return list(self._cells)

    def history(self, *, limit: int = 20) -> str:
        """One line per cell, oldest first, for the most recent ``limit`` cells."""
        if limit <= 0 or not self._cells:
            return ""
        lines: list[str] = []
        used = 0
        for cell in reversed(self._cells[-limit:]):
            line = _line(cell)
            if lines and used + len(line) + 1 > HISTORY_CHARS:
                break
            lines.append(line)
            used += len(line) + 1
        lines.reverse()
        return "\n".join(lines)

    @property
    def output(self) -> str:
        """Whatever the last run printed."""
        return "".join(self.interp.output)

    @property
    def steps(self) -> int:
        """How many interpreter steps the last run took."""
        return self.interp.steps

    @property
    def evicted(self) -> list[str]:
        """Names dropped to stay inside the namespace budget, in eviction order."""
        return list(self._evicted)

    @property
    def last_error(self) -> str:
        """``"Type: message"`` when the last run failed, ``""`` when it succeeded."""
        return self._last_error

    # -- internals --------------------------------------------------------
    def _parse(self, code: str) -> list[tuple]:
        try:
            return _parser.parse(code)
        except SyntaxIssue as issue:
            raise SandboxSyntaxError(issue.message, issue.line) from None

    def _fail(
        self, code: str, before: dict[str, object], started: float, exc: SandboxError
    ) -> None:
        self._restore(before)
        self._last_error = _error_text(exc)
        self._record(code, "error", self._last_error, None, before, started)

    def _restore(self, before: dict[str, object]) -> None:
        self.env.vars.clear()
        self.env.vars.update(before)

    def _record(
        self,
        code: str,
        status: str,
        error: str,
        value: object,
        before: dict[str, object],
        started: float,
    ) -> None:
        current = self.env.vars
        added = sorted(
            name for name in current if name not in self._builtins and name not in before
        )
        changed = sorted(
            name
            for name, old in before.items()
            if name not in self._builtins and name in current and current[name] is not old
        )
        self._cells.append(
            Cell(
                id=self._next_id,
                code=code,
                status=status,
                error=error,
                value_preview=_preview(self.interp, value) if status == "ok" else "",
                added=added,
                changed=changed,
                duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
            )
        )
        self._next_id += 1
        if len(self._cells) > self.max_cells:
            del self._cells[: len(self._cells) - self.max_cells]
        self._enforce_budget()

    def _enforce_budget(self) -> None:
        if self.max_namespace_bytes <= 0:
            return
        sizes = {name: _estimate(self.env.vars[name]) for name in self.names()}
        total = sum(sizes.values())
        if total <= self.max_namespace_bytes:
            return
        candidates = sorted(
            (
                (size, name)
                for name, size in sizes.items()
                if _kind(self.env.vars[name]) == "value"
            ),
            reverse=True,
        )
        while total > self.max_namespace_bytes and candidates:
            size, name = candidates.pop(0)
            if name not in self.env.vars:
                continue
            self.env.vars.pop(name)
            self._evicted.append(name)
            total -= size


def _error_text(exc: SandboxError) -> str:
    if isinstance(exc, SandboxRuntimeError):
        return f"{exc.exc_type}: {exc.message}"
    if isinstance(exc, SandboxSyntaxError):
        return f"SyntaxError: {exc.message}"
    return f"{type(exc).__name__}: {exc}"


def _container_len(value: object) -> int | None:
    if type(value) not in _CONTAINERS:
        return None
    try:
        return len(cast(Sized, value))
    except Exception:
        return None


def _kind(value: object) -> str:
    if isinstance(value, Module):
        return "module"
    if isinstance(value, _CALLABLES) or callable(value):
        return "callable"
    return "value"


def _estimate(value: object) -> int:
    try:
        size = sys.getsizeof(value)
    except Exception:
        size = 0
    count = _container_len(value)
    if count:
        size += count * 8
    return min(size, _CANDIDATE_CAP)


def _preview(interp: Interpreter, value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str | bytes):
        text = repr(value[:200])
    elif (count := _container_len(value)) is not None and count > 2_000:
        text = f"<{type(value).__name__} of {count}>"
    else:
        try:
            text = interp.repr(value)
        except Exception:
            text = f"<{type(value).__name__}>"
    text = " ".join(text.split())
    return text if len(text) <= PREVIEW_CHARS else text[: PREVIEW_CHARS - 1] + "…"


def _name_list(names: list[str]) -> str:
    if len(names) <= LISTED_NAMES:
        return ", ".join(names)
    return ", ".join(names[:LISTED_NAMES]) + f", +{len(names) - LISTED_NAMES}"


def _line(cell: Cell) -> str:
    parts = [f"c{cell.id} {cell.status}"]
    if cell.status != "ok":
        parts.append(cell.error or "error")
        return " · ".join(parts)
    count = max(1, len(cell.code.strip().splitlines()))
    parts.append(f"{count} line" + ("" if count == 1 else "s"))
    if cell.value_preview:
        parts.append(f"-> {cell.value_preview}")
    if cell.added:
        parts.append(f"added {_name_list(cell.added)}")
    if cell.changed:
        parts.append(f"changed {_name_list(cell.changed)}")
    return " · ".join(parts)
