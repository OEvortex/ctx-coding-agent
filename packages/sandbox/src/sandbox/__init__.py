"""A small, dependency-free Python sandbox for LLM-written tools code.

Async from the ground up: every run is a coroutine, ``await`` on a host tool suspends the
sandbox without blocking the event loop, and the host supplies exactly the capabilities it
wants a snippet to see.

    from sandbox import Sandbox

    tools = {"search": async_search, "now": time.time}
    sandbox = Sandbox(tools=tools, limits=Limits(seconds=5))
    result = await sandbox.run(code, inputs={"query": "widgets"})
"""

from __future__ import annotations

import asyncio
import inspect
import time
from dataclasses import dataclass
from typing import Any

from sandbox import builtins as _builtins
from sandbox import modules as _modules
from sandbox import parsing as _parser
from sandbox.errors import (
    Frame,
    Raised,
    SandboxError,
    SandboxLimitError,
    SandboxRuntimeError,
    SandboxSyntaxError,
    SandboxTimeout,
    SyntaxIssue,
)
from sandbox.interp import BREATH, Env, Interpreter, Module, Tool
from sandbox.interp import Raised as _Raised

__version__ = "0.2.0"

__all__ = [
    "Cell",
    "Limits",
    "Sandbox",
    "SandboxError",
    "SandboxLimitError",
    "SandboxRuntimeError",
    "SandboxSyntaxError",
    "SandboxTimeout",
    "Session",
    "run",
    "run_sync",
]


@dataclass(slots=True)
class Limits:
    """Budgets for one run. Every one is enforced; a run that exceeds any of them raises."""

    seconds: float = 5.0
    max_steps: int = 2_000_000
    max_tool_calls: int = 64
    max_output: int = 200_000
    max_depth: int = 100
    max_sleep: float = 10.0


class Sandbox:
    """A reusable sandbox: tools, limits and the import allowlist live here."""

    def __init__(
        self,
        *,
        tools: dict[str, Any] | None = None,
        limits: Limits | None = None,
        write=None,
        modules: dict[str, Module] | None = None,
    ) -> None:
        self.limits = limits or Limits()
        #: Set by the host to stop a run between steps (a page's stop key). The
        #: interpreter checks it with the deadline, so it costs one attribute read
        #: per 1024 statements.
        self.abort = False
        self.write = write
        self.readonly = frozenset()
        self._modules: dict[str, Module] | None = None
        self._extra_modules = dict(modules or {})
        self._member_cache: dict[type, frozenset[str]] = {}
        self.tools: dict[str, Tool] = {}
        self.output: str = ""
        self.steps: int = 0
        for name, fn in (tools or {}).items():
            if not name.isidentifier():
                raise ValueError(f"tool name {name!r} is not a valid identifier")
            is_async = inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(
                type(fn).__call__
            )
            self.tools[name] = Tool(name, fn, is_async)

    # -- hooks the interpreter calls --------------------------------------
    def builtin_table(self, interp: Interpreter) -> dict[str, Any]:
        table = _builtins.make_builtins(interp)
        table.update(self.tools)
        return table

    def import_module(self, name: str) -> Module:
        if self._modules is None:
            self._modules = {**_modules.build_modules(), **self._extra_modules}
        module = self._modules.get(name)
        if module is None:
            raise _Raised("ModuleNotFoundError", f"No module named '{name}'")
        parts = name.split(".")
        owner = self._modules.get(parts[0])
        if owner is not None:
            for index in range(1, len(parts)):
                child = self._modules.get(".".join(parts[: index + 1]))
                if child is None:
                    break
                owner.attrs[parts[index]] = child
                owner = child
        return module

    def root_module(self, name: str) -> Module:
        return self._modules[name.split(".")[0]] if self._modules else self.import_module(name)

    def host_members(self, host_type: type) -> frozenset[str]:
        cached = self._member_cache.get(host_type)
        if cached is not None:
            return cached
        names = frozenset(name for name in dir(host_type) if not name.startswith("_"))
        self._member_cache[host_type] = names
        return names

    # -- running ----------------------------------------------------------
    async def run(self, code: str, *, inputs: dict[str, Any] | None = None) -> Any:
        """Run ``code`` and return the value of its last expression."""
        try:
            program = _parser.parse(code)
        except SyntaxIssue as issue:
            raise SandboxSyntaxError(issue.message, issue.line) from None
        interp = Interpreter(self)
        interp.deadline = time.monotonic() + self.limits.seconds
        env = Env()
        env.vars.update(interp.builtins)
        env.vars.update(inputs or {})
        self.import_module("math")
        _modules.bind_dynamic(self._modules or {}, interp)
        try:
            await _drive(interp, interp.run(program, env))
        except Raised as exc:
            raise SandboxRuntimeError(exc.exc_type, exc.message, frames=exc.frames) from None
        self.output = "".join(interp.output)
        self.steps = interp.steps
        return interp.last_value

    def run_sync(self, code: str, *, inputs: dict[str, Any] | None = None) -> Any:
        """Run ``code`` from synchronous host code."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.run(code, inputs=inputs))
        raise SandboxError("run_sync() cannot be used inside a running event loop; await run()")


async def _drive(interp: Interpreter, gen) -> Any:
    try:
        request = gen.send(None)
    except StopIteration as stop:
        return stop.value
    while True:
        if request is BREATH:
            # A pure-compute program would otherwise hold the event loop for its whole
            # budget: no repaint, no keystroke, no stop request.
            await asyncio.sleep(0)
            answer = None
        else:
            try:
                answer = await request
            except Raised:
                raise
            except BaseException as exc:
                try:
                    request = gen.throw(Raised(type(exc).__name__, str(exc)))
                except StopIteration as stop:
                    return stop.value
                except Raised as raised:
                    raise _annotate(interp, raised) from None
                continue
        try:
            request = gen.send(answer)
        except StopIteration as stop:
            return stop.value
        except Raised as raised:
            raise _annotate(interp, raised) from None


def _annotate(interp: Interpreter, raised: Raised) -> Raised:
    if not raised.frames:
        raised.frames = [Frame("main", 0)]
    return raised


async def run(
    code: str,
    *,
    tools: dict[str, Any] | None = None,
    inputs: dict[str, Any] | None = None,
    limits: Limits | None = None,
    write=None,
) -> Any:
    """One-shot convenience wrapper: build a sandbox, run the snippet, return its value."""

    return await Sandbox(tools=tools, limits=limits, write=write).run(code, inputs=inputs)


def run_sync(
    code: str,
    *,
    tools: dict[str, Any] | None = None,
    inputs: dict[str, Any] | None = None,
    limits: Limits | None = None,
    write=None,
) -> Any:
    """Blocking variant of :func:`run`, for scripts and synchronous hosts."""

    return Sandbox(tools=tools, limits=limits, write=write).run_sync(code, inputs=inputs)


# Imported last: ``sandbox.session`` imports the private helpers above, so a top-level
# import here would be circular. A name lookup on the package is all a caller needs.
from sandbox.session import Cell, Session  # noqa: E402  (see the note above)
