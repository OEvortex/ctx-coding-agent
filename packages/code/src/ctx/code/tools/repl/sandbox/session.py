"""A persistent namespace: the cell model behind a conversation-scoped ``run_python``.

A :class:`Session` holds one :class:`~sandbox.interp.Interpreter` and one
:class:`~sandbox.interp.Env` for as long as a conversation lasts, so a name defined in one
call is still there in the next::

    session = Session(Sandbox(tools={"search": async_search}))
    await session.run("rows = [1, 2, 3]")
    await session.run("len(rows)")           # 3

Everything that belongs to one run — steps, tool calls, deadline, printed output, the value
of the last expression — is reset exactly as :meth:`sandbox.Sandbox.run` starts a fresh
interpreter, so the budgets keep their per-run meaning. Every call records a :class:`Cell`,
and named cells can be re-run, edited or deleted later while keeping their provenance. By
default the namespace is never pruned: a name stays live until ``del``, ``reset`` or a
targeted cell deletion removes it.
"""

from __future__ import annotations

import contextlib
import inspect
import sys
import time
from collections.abc import Sized
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from ctx.code.tools.repl.sandbox import _drive, _parser
from ctx.code.tools.repl.sandbox.errors import (
    Raised,
    SandboxError,
    SandboxRuntimeError,
    SandboxSyntaxError,
    SyntaxIssue,
)
from ctx.code.tools.repl.sandbox.interp import (
    BoundMethod,
    Builtin,
    Class,
    Env,
    Function,
    Interpreter,
    Module,
    Tool,
)
from ctx.code.tools.repl.sandbox.modules import bind_dynamic
from ctx.code.tools.repl.sandbox.tools import ToolRegistry, flatten_tools

if TYPE_CHECKING:
    from ctx.code.tools.repl.sandbox import Sandbox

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
    name: str = ""
    output: str = ""
    import_ms: int = 0

    @property
    def label(self) -> str:
        return f"cell:{self.name}" if self.name else f"c{self.id}"


class Session:
    """One interpreter, one namespace, many runs."""

    def __init__(
        self, sandbox: Sandbox, *, max_namespace_bytes: int = 0, max_cells: int = 200
    ) -> None:
        self.sandbox = sandbox
        #: Opt-in namespace budget; ``0`` (the default) means no pruning at all.
        self.max_namespace_bytes = max_namespace_bytes
        self.max_cells = max_cells
        self.interp = Interpreter(sandbox)
        self.env = Env()
        self.env.vars.update(self.interp.builtins)
        self._builtins = set(self.env.vars)
        self._builtins.add("_")
        self.env.vars["_"] = None
        self.sandbox.import_module("math")
        bind_dynamic(getattr(sandbox, "_modules", None) or {}, self.interp)
        self._cells: list[Cell] = []
        self._next_id = 1
        self._evicted: list[str] = []
        self._last_error = ""
        self._named: dict[str, int] = {}
        self._cell_sources: dict[str, str] = {}
        self._owner: dict[str, str] = {}
        self._current_label = ""
        self.sandbox.inspect = self._inspect_view
        self.sandbox.drop_names = self._guest_drop

    # -- running ----------------------------------------------------------
    async def run(
        self, code: str, *, cell_name: str | None = None, label: str | None = None
    ) -> Any:
        """Run ``code`` against the session namespace; return its last expression's value.

        ``cell_name`` registers a named, addressable cell; re-running the same name drops
        only the names that cell previously owned before recording fresh provenance.
        """
        interp = self.interp
        self.sandbox.begin_run()
        cell_id = self._next_id
        if cell_name is not None:
            self._drop_cell_names(cell_name)
        interp.steps = 0
        interp.tool_calls = 0
        interp.tool_counts = {}
        interp.import_seconds = 0.0
        interp.call_stack = []
        interp.line = 0
        interp.col = 0
        interp.cell = cell_id
        self._current_label = f"cell:{cell_name}" if cell_name else f"c{cell_id}"
        interp.deadline = time.monotonic() + self.sandbox.limits.seconds
        interp.output = []
        interp.output_bytes = 0
        interp.last_value = None
        self.sandbox.abort = False
        self._last_error = ""
        before = dict(self.env.vars)
        owners = dict(self._owner)
        started = time.perf_counter()
        try:
            program = self._parse(code)
            self.sandbox.register_cell(cell_id, code, program)
            if cell_name is not None:
                self._named[cell_name] = cell_id
                self._cell_sources[cell_name] = code
                self.sandbox.cell_labels[cell_id] = f"cell:{cell_name}"
            gen = interp.run(program, self.env)
            try:
                await _drive(interp, gen)
            finally:
                with contextlib.suppress(Exception):
                    gen.close()
        except SandboxError as exc:
            self._fail(code, before, owners, started, exc, cell_name=cell_name)
            raise
        except Raised as raised:
            failure = SandboxRuntimeError(raised.exc_type, raised.message, frames=raised.frames)
            self._fail(code, before, owners, started, failure, cell_name=cell_name)
            raise failure from None
        value = interp.last_value
        self.env.vars["_"] = value
        self._record(code, "ok", "", value, before, started, cell_name=cell_name, label=label)
        return value

    async def run_cell(self, name: str, code: str | None = None) -> Any:
        """Re-run a named cell, optionally replacing its source first (edit + re-run)."""
        if name not in self._cell_sources and code is None:
            raise SandboxRuntimeError("NameError", f"no cell named '{name}'")
        source = self._cell_sources[name] if code is None else code
        return await self.run(source, cell_name=name)

    def delete_cell(self, name: str) -> list[str]:
        """Forget a named cell and drop the names it defined; other cells stay untouched."""
        self._cell_sources.pop(name, None)
        self._named.pop(name, None)
        dropped = self._drop_cell_names(name)
        self._cells = [cell for cell in self._cells if cell.name != name]
        return dropped

    def _drop_cell_names(self, name: str) -> list[str]:
        label = f"cell:{name}"
        owners = {n for n, owner in self._owner.items() if owner == label}
        dropped = self.drop(*sorted(owners))
        for dropped_name in dropped:
            self._owner.pop(dropped_name, None)
        return dropped

    def _inspect_view(self) -> tuple[dict[str, object], dict[str, str]]:
        names = self.names()
        return self.namespace(), {
            name: self._owner.get(name) or self._current_label for name in names
        }

    def _guest_drop(self, names: list[str]) -> list[str]:
        dropped = self.drop(*names)
        for name in dropped:
            self._owner.pop(name, None)
        return dropped

    def stop(self) -> None:
        """Ask the running program to stop at its next step.

        Cooperative and safe from another thread: the interpreter reads the flag with
        its deadline, so a program that is spinning in a loop stops instead of holding
        the session until its clock runs out.
        """
        self.sandbox.abort = True

    def set_module(self, name: str, attrs: dict[str, Any]) -> None:
        """Publish a host-built module proxy (e.g. ``tools``) into the namespace."""

        module = Module(name, dict(attrs))
        self.env.vars[name] = module
        self.interp.builtins[name] = module
        self._builtins.add(name)

    def rebind(self, tools: dict[str, Any]) -> list[str]:
        """Replace the host tools the namespace exposes, keeping every user name.

        Returns the tool names that left the namespace. A user name that shadows a tool
        keeps shadowing it, and a dropped tool never removes user data.
        """
        previous = dict(self.sandbox.tools)
        fresh: dict[str, Tool] = {}
        registry = ToolRegistry()
        for path, spec in flatten_tools(tools).items():
            for part in path.split("."):
                if not part.isidentifier():
                    raise ValueError(f"tool name {path!r} is not a valid identifier path")
            is_async = (
                spec.async_
                if spec.async_ is not None
                else inspect.iscoroutinefunction(spec.fn)
                or inspect.iscoroutinefunction(type(spec.fn).__call__)
            )
            fresh[path] = Tool(path, spec.fn, is_async, spec=spec, path=path)
            registry.register(spec)
        self.sandbox.tools = fresh
        self.sandbox.registry = registry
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
            self._owner.pop(name, None)
        return dropped

    def drop(self, *names: str) -> list[str]:
        """Forget the named user names that exist; builtins and tools are never dropped."""
        dropped: list[str] = []
        for name in names:
            if name in self._builtins or name not in self.env.vars:
                continue
            self.env.vars.pop(name)
            self._owner.pop(name, None)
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

    def provenance(self) -> dict[str, str]:
        """Which cell defined each live name, e.g. ``{"rows": "cell:load_rows"}``."""
        return {name: self._owner.get(name, "") for name in self.names()}

    def cell_source(self, name: str) -> str | None:
        """The current source of a named cell, if it exists."""
        return self._cell_sources.get(name)

    def named_cells(self) -> dict[str, str]:
        """A copy of every named cell and its source."""
        return dict(self._cell_sources)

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
    def import_seconds(self) -> float:
        """Time spent in import statements during the last run."""
        return self.interp.import_seconds

    @property
    def tool_counts(self) -> dict[str, int]:
        """How many times each host tool was called during the last run."""
        return dict(self.interp.tool_counts)

    @property
    def evicted(self) -> list[str]:
        """Names dropped to stay inside an explicitly configured namespace budget."""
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
        self,
        code: str,
        before: dict[str, object],
        owners: dict[str, str],
        started: float,
        exc: SandboxError,
        *,
        cell_name: str | None = None,
    ) -> None:
        self._restore(before, owners)
        self._last_error = _error_text(exc)
        self._record(code, "error", self._last_error, None, before, started, cell_name=cell_name)

    def _restore(self, before: dict[str, object], owners: dict[str, str] | None = None) -> None:
        self.env.vars.clear()
        self.env.vars.update(before)
        if owners is not None:
            self._owner = owners

    def _record(
        self,
        code: str,
        status: str,
        error: str,
        value: object,
        before: dict[str, object],
        started: float,
        *,
        cell_name: str | None = None,
        label: str | None = None,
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
        removed = [name for name in before if name not in current and name not in self._builtins]
        cell_label = label or (f"cell:{cell_name}" if cell_name else f"c{self._next_id}")
        for name in (*added, *changed):
            self._owner[name] = cell_label
        for name in removed:
            self._owner.pop(name, None)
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
                name=cell_name or "",
                output="".join(self.interp.output),
                import_ms=int(self.interp.import_seconds * 1000),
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
            self._owner.pop(name, None)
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
    if cell.name:
        parts[0] += f" ({cell.name})"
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
