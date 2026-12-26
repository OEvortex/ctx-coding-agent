"""A small, dependency-free Python sandbox for LLM-written tools code.

Async from the ground up: every run is a coroutine, ``await`` on a host tool suspends the
sandbox without blocking the event loop, and the host supplies exactly the capabilities it
wants a snippet to see.

    from ctx.code.tools.repl.sandbox import Sandbox

    tools = {"search": async_search, "now": time.time}
    sandbox = Sandbox(tools=tools, limits=Limits(seconds=5))
    result = await sandbox.run(code, inputs={"query": "widgets"})
"""

from __future__ import annotations

import asyncio
import inspect
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ctx.code.tools.repl.sandbox import builtins as _builtins
from ctx.code.tools.repl.sandbox import modules as _modules
from ctx.code.tools.repl.sandbox import parsing as _parser
from ctx.code.tools.repl.sandbox.errors import (
    Frame,
    Raised,
    SandboxError,
    SandboxLimitError,
    SandboxRuntimeError,
    SandboxSyntaxError,
    SandboxTimeout,
    SyntaxIssue,
)
from ctx.code.tools.repl.sandbox.interp import BREATH, Env, Interpreter, Module, Tool
from ctx.code.tools.repl.sandbox.interp import Raised as _Raised
from ctx.code.tools.repl.sandbox.result import Diagnostic, ExecutionResult, diagnostic_for
from ctx.code.tools.repl.sandbox.tools import ToolHooks, ToolRegistry, ToolSpec, flatten_tools

__version__ = "0.2.0"

__all__ = [
    "Cell",
    "Diagnostic",
    "ExecutionResult",
    "Frame",
    "Limits",
    "Sandbox",
    "SandboxError",
    "SandboxLimitError",
    "SandboxRuntimeError",
    "SandboxSyntaxError",
    "SandboxTimeout",
    "Session",
    "ToolHooks",
    "ToolRegistry",
    "ToolSpec",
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
        hooks: ToolHooks | None = None,
    ) -> None:
        self.limits = limits or Limits()
        self.hooks = hooks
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
        self.registry = ToolRegistry()
        self.run_id: str | None = None
        self._call_seq = 0
        self.tool_call_log: list[Any] = []
        self.output: str = ""
        self.steps: int = 0
        #: Source of every cell, cached by cell id so frames from older cells can be
        #: rendered when a function defined there fails in a later run.
        self.sources: dict[int, str] = {}
        #: Cell id -> display label for named cells, e.g. ``cell:load_rows``.
        self.cell_labels: dict[int, str] = {}
        #: Hooks installed by a :class:`~sandbox.session.Session` for guest introspection.
        self.inspect: Callable[[], tuple[dict[str, Any], dict[str, str]]] | None = None
        self.drop_names: Callable[[list[str]], list[str]] | None = None
        #: Optional tool-catalog search hook: ``(query, limit) -> str``, installed by
        #: the host so scripts can discover tool signatures without loading all of them
        #: into the model's context.
        self.tool_catalog: Callable[[str, int], str] | None = None
        #: AST-node identity -> the cell id that parsed it, so a function keeps the
        #: provenance of the cell where it was written.
        self.cell_map: dict[int, int] = {}
        #: Approved extra packages, bound as guarded module proxies.
        self.extra_packages: list[str] = []
        for spec in flatten_tools(tools or {}).values():
            for part in spec.name.split("."):
                if not part.isidentifier():
                    raise ValueError(f"tool name {spec.name!r} is not a valid identifier path")
            is_async = (
                spec.async_
                if spec.async_ is not None
                else inspect.iscoroutinefunction(spec.fn)
                or inspect.iscoroutinefunction(type(spec.fn).__call__)
            )
            self.registry.register(spec)
            self.tools[spec.name] = Tool(spec.name, spec.fn, is_async, spec=spec, path=spec.name)

    # -- hooks the interpreter calls --------------------------------------
    def builtin_table(self, interp: Interpreter) -> dict[str, Any]:
        table = _builtins.make_builtins(interp)
        table.update(self.tools)
        if "tools" not in self.tools:
            table["tools"] = self.tool_module()
        return table

    def tool_module(self) -> Module:
        """The guest-visible ``tools`` namespace, nested by dotted tool path."""
        root = Module("tools", {})
        for path, tool in self.tools.items():
            parts = path.split(".")
            node = root
            for part in parts[:-1]:
                child = node.attrs.get(part)
                if not isinstance(child, Module):
                    child = Module(f"{node.name}.{part}", {})
                    node.attrs[part] = child
                node = child
            node.attrs[parts[-1]] = tool
        return root

    # -- run identity and call records -------------------------------------
    def begin_run(self, run_id: str | None = None) -> str:
        """Start a run's call-key namespace and clear its admitted-call log."""
        self.run_id = run_id or uuid.uuid4().hex[:8]
        self._call_seq = 0
        self.tool_call_log = []
        return self.run_id

    def next_call_key(self) -> str:
        if self.run_id is None:
            self.begin_run()
        self._call_seq += 1
        return f"{self.run_id}:{self._call_seq}"

    def record_tool_call(self, record: Any) -> None:
        self.tool_call_log.append(record)

    def scan_tools(self, code: str) -> list[str]:
        from ctx.code.tools.repl.sandbox.tools import scan_tools

        return scan_tools(code)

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

    # -- cells and approved packages --------------------------------------
    def cell_of(self, node: tuple, default: int = 0) -> int:
        """The cell id that defined this AST node, or ``default`` if unknown."""
        return self.cell_map.get(id(node), default)

    def register_cell(self, cell_id: int, code: str, program: list[tuple] | None = None) -> None:
        """Cache one cell's source and map its AST nodes to ``cell_id``."""
        self.sources[cell_id] = code
        if len(self.sources) > 400:
            for old in sorted(self.sources)[: len(self.sources) - 400]:
                self.sources.pop(old, None)
        if program is not None:
            if len(self.cell_map) > 200_000:
                self.cell_map.clear()
            for statement in program:
                _map_nodes(statement, cell_id, self.cell_map)

    def add_package(self, name: str) -> Module:
        """Expose an approved host package as a guarded module proxy."""
        import importlib

        root = name.split(".")[0]
        host = importlib.import_module(root)
        if name != root:
            for part in name.split(".")[1:]:
                host = getattr(host, part)
        attrs = {attr: getattr(host, attr) for attr in dir(host) if not attr.startswith("_")}
        module = Module(name, attrs)
        if self._modules is None:
            self._modules = {**_modules.build_modules(), **self._extra_modules}
        self._modules[name] = module
        self._extra_modules[name] = module
        if root not in self.extra_packages:
            self.extra_packages.append(root)
        return module

    # -- running ----------------------------------------------------------
    async def run(
        self, code: str, *, inputs: dict[str, Any] | None = None, run_id: str | None = None
    ) -> Any:
        """Run ``code`` and return the value of its last expression."""
        self.begin_run(run_id)
        try:
            program = _parser.parse(code)
        except SyntaxIssue as issue:
            raise SandboxSyntaxError(issue.message, issue.line) from None
        self.register_cell(1, code, program)
        interp = Interpreter(self)
        interp.cell = 1
        interp.deadline = time.monotonic() + self.limits.seconds
        env = Env()
        env.vars.update(interp.builtins)
        env.vars.update(inputs or {})
        self.import_module("math")
        _modules.bind_dynamic(self._modules or {}, interp)
        try:
            await _drive(interp, interp.run(program, env))
        except Raised as exc:
            self.output = "".join(interp.output)
            self.steps = interp.steps
            raise SandboxRuntimeError(exc.exc_type, exc.message, frames=exc.frames) from None
        self.output = "".join(interp.output)
        self.steps = interp.steps
        return interp.last_value

    async def execute(
        self, code: str, *, inputs: dict[str, Any] | None = None, run_id: str | None = None
    ) -> ExecutionResult:
        """Run ``code`` and return a structured result instead of raising."""
        try:
            value = await self.run(code, inputs=inputs, run_id=run_id)
        except SandboxError as exc:
            return ExecutionResult(
                ok=False,
                error=diagnostic_for(exc),
                logs=self.output,
                tool_calls=tuple(self.tool_call_log),
            )
        return ExecutionResult(
            ok=True, value=value, logs=self.output, tool_calls=tuple(self.tool_call_log)
        )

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
    except Raised as raised:
        raise _annotate(interp, raised) from None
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


def _map_nodes(node: Any, cell_id: int, out: dict[int, int]) -> None:
    """Record the defining cell for every AST tuple in a parsed cell."""
    if isinstance(node, tuple):
        out[id(node)] = cell_id
        for item in node:
            _map_nodes(item, cell_id, out)
    elif isinstance(node, list):
        for item in node:
            _map_nodes(item, cell_id, out)


def _annotate(interp: Interpreter, raised: Raised) -> Raised:
    raised.frames = interp.last_frames or interp.frames_snapshot()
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
from ctx.code.tools.repl.sandbox.session import Cell, Session  # noqa: E402  (see the note above)
