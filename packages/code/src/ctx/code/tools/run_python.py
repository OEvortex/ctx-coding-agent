"""``run_python`` — a persistent Python program where every session tool is an async function.

Two things make this tool worth its context. The first is the namespace: a script runs in
the same session as the one before it, so `rows = await read(...)` in one call is still
`rows` in the next, and helpers written once keep working. Nothing is pruned behind the
model's back; names live until `del`, a targeted `reset`, or clearing the session. Every
result ends with a short ``state:`` footer naming what is live, plus the clock used.

The second is context: a task that needs three tool results combined should not put three
raw outputs into the conversation. The program calls the tools, keeps the intermediate
text inside the sandbox, and returns one value.

Tool calls made from inside a program are governed exactly like calls the model makes
directly: the permission gate runs first, and anything that would prompt the user is
refused inside the script with a message saying to call the tool directly instead. A
script is a way to batch the calls the session is already allowed to make, never a way
around the gate. External packages are a separate, explicit human allow/deny decision.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from ctx.agent.tools import get_all_tools, get_parent_only_tools
from ctx.agent.tools.base import BaseTool, ToolResult
from ctx.code.live import RunTrace
from ctx.code.tools import catalog, repl
from ctx.code.tools import packages as pkg_mod
from ctx.code.tools.grammars import constrained
from ctx.code.tools.packages import PackageError, package_approval
from ctx.code.tools.repl.sandbox import Limits, Sandbox
from ctx.code.tools.repl.sandbox.errors import (
    SandboxLimitError,
    SandboxRuntimeError,
    SandboxSyntaxError,
    SandboxTimeout,
    render_traceback,
)
from ctx.code.tools.repl.sandbox.tools import ToolHooks, ToolSpec, scan_tools
from ctx.core.permissions import PermissionDecision, check_permission

#: Result text the model reads back.
MAX_RESULT_CHARS = 40_000
#: One tool result as the guest program sees it, so a single read cannot drown the program.
MAX_TOOL_CHARS = 30_000
#: Generous default when the caller does not choose a clock; any explicit ``timeout_s`` wins.
DEFAULT_TIMEOUT_S = 300.0
#: Printed output kept in the result body: head + tail, with a pointer to the rest.
OUTPUT_HEAD_LINES = 40
OUTPUT_TAIL_LINES = 20
#: Tools a program may not call: itself, anything interactive, and anything that
#: starts another agent conversation.
NOT_CALLABLE = frozenset({"run_python", "codemode", "ask_user", "swarm", "board", "tool_search"})
#: Names in the footer: enough to remind the model of what it built, short enough to be free.
STATE_LIMIT = 6
_CELL_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")


class RunPythonParams(BaseModel):
    code: str = Field(
        default="",
        description=(
            "The Python program to run. The value of its last expression is returned. "
            "Names it defines persist for the next call in this session."
        ),
    )
    commentary: str = Field(
        default="",
        description=(
            "A 3-6 word note on what this program does, shown in the UI in place of the "
            "code, e.g. 'summarise failing tests'."
        ),
    )
    timeout_s: float | None = Field(
        default=None,
        description=(
            f"Wall-clock budget in seconds for this call, chosen by you (default "
            f"{DEFAULT_TIMEOUT_S:g}s). There is no hidden step limit; this clock is the limit."
        ),
    )
    reset: bool | list[str] = Field(
        default=False,
        description=(
            "True drops every name in the session namespace; a list of names drops only "
            "those names, keeping everything else."
        ),
    )
    structured: bool = Field(
        default=False,
        description=(
            "Return the last expression's value as structured data on the tool result, "
            "in addition to the readable text."
        ),
    )
    packages: list[str] = Field(
        default_factory=list,
        description=(
            "External packages needed by this program, e.g. ['requests', 'pyyaml>=6']. "
            "Each requires an explicit user allow/deny before anything is installed; "
            "denied packages fail the run cleanly."
        ),
    )
    cell: str | None = Field(
        default=None,
        description=(
            "Name this cell (e.g. 'load_rows') so it can be re-run, edited or deleted "
            "later, and so `state()` shows which cell defined each live name."
        ),
    )
    run_cell: str | None = Field(
        default=None,
        description=(
            "Re-run a named cell by name without re-sending the other cells; "
            "pass code to edit it first."
        ),
    )
    delete_cell: str | None = Field(
        default=None,
        description=(
            "Delete a named cell and drop the names it defined, without touching other cells."
        ),
    )

    @field_validator("timeout_s")
    @classmethod
    def _positive_timeout(cls, value: float | None) -> float | None:
        if value is not None and value <= 0:
            raise ValueError("timeout_s must be positive")
        return value


class RunPythonTool(BaseTool):
    name = "run_python"
    constrained_sampling = constrained("run_python")
    tool_icon = "λ"
    params = RunPythonParams
    #: A program can call a mutating tool, so the gate has to run for the program.
    mutating = True
    parallel_safe = False
    description = (
        "Run one Python program that does a whole step, instead of a chain of tool calls: "
        "every other tool is an async function inside it (`text = await read(path='a.py')`, "
        "`hits = await search(pattern='def ')`, `out = await bash(command='pytest -q')`; "
        "`await tools.read(...)` is equivalent), and only the last expression's value enters "
        "the chat. `find_tool('slack')` (also `tool_search(...)`) searches the tool catalog "
        "for signatures without loading them into context. Reach for it as soon as a step "
        "needs two or more results combined — read the files a search found, count what tests "
        "failed, parse a log, walk a directory — because the intermediate output stays inside "
        "the program; use `bash` instead for a single command or anything with shell semantics. "
        "The namespace persists across calls with no silent pruning: names, imports and helpers "
        "stay until `del` or reset. `state()` (also `vars()`/`dir()`) prints every live name "
        "with type, size, cell provenance and a one-line preview without returning it; `_` "
        "holds the last result. Name a cell with `cell='load_rows'` to re-run it later with "
        "`run_cell`, edit it with code + `run_cell`, or remove it with `delete_cell`. "
        "Errors show a real traceback with line numbers and source, even into older cells. "
        "Set `timeout_s` to choose the clock (default 300s, no hidden step wall); "
        "`structured=True` also returns the last value as data; `reset=['a','b']` drops "
        "specific names; `packages=['pyyaml']` requests external packages behind an explicit "
        "user allow/deny prompt (approved packages run inside the sandbox jail, no ambient "
        "filesystem or network). Imports outside the allowlist and files/network except through "
        "tools are refused. Match statements, generators and `except*` work. Bounds: 64 KB of "
        "printed output, 40 tool calls."
    )

    #: Wiring surface the runtime fills in when this tool is the session's code tool
    #: (``ctx.agent.runtime._wire_codemode``): the live tool list, the extension bus,
    #: the permission gate and the conversation's identity. Left empty, the tool falls
    #: back to the global registry and ``ctx.core.permissions.check_permission``.
    tool_source: Callable[[], list[BaseTool]] | None = None
    extensions: Any = None
    permission: Callable[[BaseTool, dict], Any] | None = None
    #: Optional human approval hook for external packages. Takes a PackagePlan and returns
    #: a bool; when unset the turn engine's approval context decides, and without either
    #: the request fails closed.
    package_permission: Callable[[Any], Any] | None = None
    session_key: str | None = None

    def __init__(self) -> None:
        self._session: Any = None
        self._session_key: str | None = None
        self._bound_names: frozenset[str] = frozenset()
        self._cancel: asyncio.Event | None = None
        self._trace: RunTrace | None = None
        self._live_trace: RunTrace | None = None
        self._busy = False
        self._tool_by_name: dict[str, BaseTool] = {}

    def refresh(self) -> None:
        """Nothing to rebuild: the description names no tools, so no stale catalog."""
        return None

    def close_session(self) -> None:
        """Forget the namespace: the conversation this tool served is over."""
        self._session = None
        self._session_key = None
        self._bound_names = frozenset()
        repl.clear()

    def format_call(self, params: RunPythonParams) -> str:
        note = params.commentary.strip()
        if note:
            return note
        code = params.code or (f"cell:{params.run_cell}" if params.run_cell else "")
        first = next((line.strip() for line in code.splitlines() if line.strip()), "")
        return first[:80] or "python"

    def format_preview(self, params: RunPythonParams) -> str | None:
        return params.code

    # -- execution -------------------------------------------------------------

    async def execute(
        self, params: RunPythonParams, cancel_event: asyncio.Event | None = None
    ) -> ToolResult:
        if self._busy:
            return self._failure(
                "This program did not run: another program in this session is still "
                "executing. A run returns only when its program finishes, so call them "
                "one at a time instead of in parallel."
            )
        self._busy = True
        try:
            return await self._execute(params, cancel_event)
        finally:
            self._busy = False
            live = self._live_trace
            self._live_trace = None
            if live is not None and live.job.status == "running":
                # Every way out of a run closes its row: a trace left running would sit in
                # the sidebar forever, claiming work that is over.
                live.finish("failed", 0, "ended without a result")

    async def _execute(
        self, params: RunPythonParams, cancel_event: asyncio.Event | None
    ) -> ToolResult:
        self._cancel = cancel_event
        session = self._ensure_session()
        timeout = DEFAULT_TIMEOUT_S if params.timeout_s is None else max(0.1, params.timeout_s)
        if not (params.code or params.run_cell or params.delete_cell):
            return self._failure("Pass code, run_cell, or delete_cell.")
        if params.delete_cell:
            return self._delete_cell(params, session, timeout)
        if params.cell is not None and not _CELL_NAME.fullmatch(params.cell):
            return self._failure(f"invalid cell name {params.cell!r}; use letters, digits, _ or -")

        source, cell_name = self._resolve_source(params, session)
        if source is None:
            return self._failure(f"no cell named {params.run_cell!r}")

        # External packages: plan -> explicit allow/deny -> foreground install -> bind.
        if params.packages:
            outcome = await self._packages(params.packages, session)
            if isinstance(outcome, ToolResult):
                return outcome

        reset_names: list[str] = []
        if params.reset is True:
            reset_names = session.reset()
        elif isinstance(params.reset, list):
            reset_names = session.drop(*params.reset)
        session.sandbox.limits.seconds = timeout
        # The live view: the run gets a row in the session's shell page, fed as it happens.
        trace = RunTrace(
            label=self.format_call(params), code=source, cell=self._next_cell(session)
        )
        trace.on_stop(session.stop)
        session.sandbox.write = trace.printed
        self._trace = trace
        self._live_trace = trace
        started = time.monotonic()
        cell_label = f"cell:{cell_name}" if cell_name else f"c{self._next_cell(session)}"
        try:
            scan_tools(source)
        except SandboxSyntaxError as exc:
            failure = self._syntax_failure(exc.format(source))
            trace.result(failure)
            trace.finish("failed", len(failure), "syntax")
            return self._failure(failure)
        try:
            value = await session.run(source, cell_name=cell_name)
        except SandboxSyntaxError as exc:
            text = exc.format(source)
            failure = self._syntax_failure(text)
            trace.result(failure)
            trace.finish("failed", len(failure), "syntax")
            return self._failure(failure)
        except SandboxLimitError as exc:
            failure = self._partial(exc, session, reset_names, timeout, cell_label)
            trace.result(failure)
            trace.finish("failed", len(failure), "stopped")
            return self._failure(failure)
        except SandboxRuntimeError as exc:
            failure = self._partial(exc, session, reset_names, timeout, cell_label)
            trace.result(failure)
            trace.finish("failed", len(failure), "error")
            return self._failure(failure)
        except asyncio.CancelledError:
            raise
        finally:
            self._trace = None
            repl.publish(session)
        elapsed = time.monotonic() - started
        body = self._render(value, session.output)
        footer = self._footer(
            session, reset_names, elapsed, timeout, cell_label, params.structured
        )
        if footer:
            body = f"{body}\n{footer}" if body else footer
        trace.result(body)
        trace.finish("done", len(body), f"{elapsed * 1000:.0f} ms · {len(session.names())} names")
        return ToolResult(
            success=True,
            result=body,
            structured=value if params.structured else None,
            ui_summary=(
                f"{cell_label} · {source.count(chr(10)) + 1} lines · {elapsed * 1000:.0f} ms · "
                f"{len(body)} chars · {len(session.names())} names"
            ),
            ui_details=body if len(body) <= 2_000 else body[:2_000] + "…",
            ui_data={
                "cell": cell_label,
                "names": len(session.names()),
                "structured": params.structured,
            },
        )

    def _resolve_source(
        self, params: RunPythonParams, session: Any
    ) -> tuple[str | None, str | None]:
        if params.run_cell:
            name = params.run_cell
            if not _CELL_NAME.fullmatch(name):
                return None, None
            stored = session.cell_source(name)
            if params.code:
                return params.code, name
            return stored, name
        return params.code, params.cell

    def _delete_cell(self, params: RunPythonParams, session: Any, timeout: float) -> ToolResult:
        name = params.delete_cell or ""
        if not _CELL_NAME.fullmatch(name):
            return self._failure(f"invalid cell name {name!r}")
        dropped = session.delete_cell(name)
        cell_label = f"cell:{name}"
        body = f"deleted {cell_label}" + (
            f"; dropped {', '.join(dropped)}" if dropped else "; no live names"
        )
        footer = self._footer(session, [], 0.0, timeout, cell_label, False)
        text = f"{body}\n{footer}" if footer else body
        repl.publish(session)
        return ToolResult(
            success=True,
            result=text,
            ui_summary=f"deleted {cell_label} · {len(dropped)} names",
            ui_data={"cell": cell_label, "names": len(session.names())},
        )

    async def _packages(self, specs: list[str], session: Any) -> ToolResult | None:
        try:
            plan = pkg_mod.plan_packages(specs)
        except PackageError as exc:
            return self._failure(str(exc))
        if package_approval.get() is not None:
            approved = bool(package_approval.get())
        elif callable(self.package_permission):
            try:
                decision = self.package_permission(plan)
                approved = (
                    bool(await decision) if hasattr(decision, "__await__") else bool(decision)
                )
            except Exception as exc:  # noqa: BLE001 - a broken gate denies
                return self._failure(f"package approval failed: {exc}")
        else:
            approved = False
        names = ", ".join(spec.raw for spec in plan.specs)
        if not approved:
            return self._failure(
                f"package {names} was denied by the user; nothing was installed and no code ran."
            )
        try:
            await asyncio.to_thread(pkg_mod.install_packages, plan)
        except PackageError as exc:
            return self._failure(f"package {names}: {exc}")
        bound = await pkg_mod.bind_packages(session.sandbox, plan)
        active = getattr(session, "approved_packages", None)
        if active is None:
            active = []
            session.approved_packages = active
        for name in bound:
            if name not in active:
                active.append(name)
        return None

    def _failure(self, message: str) -> ToolResult:
        return ToolResult(success=False, result=message)

    @staticmethod
    def _syntax_failure(text: str) -> str:
        return (
            f"{text}. Supported: assignments, if/while/for, match, functions, classes, "
            "generators, async generators, comprehensions, f-strings, "
            "try/except/except*, with, async with, global/nonlocal, del, imports "
            "from the allowlist. Not supported: type aliases, positional-only "
            "parameters."
        )

    def _partial(
        self,
        exc: SandboxRuntimeError,
        session: Any,
        reset_names: list[str],
        timeout: float,
        cell_label: str,
    ) -> str:
        """A failed run keeps its namespace, its traceback and what it printed."""
        head = f"{exc.exc_type}: {exc.message}" if exc.message else exc.exc_type
        if exc.exc_type == "KeyboardInterrupt" and "stopped by the host" in exc.message:
            head = (
                "KeyboardInterrupt: you stopped this run; everything defined before it is intact"
            )
        elif isinstance(exc, SandboxTimeout):
            head = f"TimeoutError: your chosen timeout of {timeout:g}s was reached"
        message = render_traceback(exc.frames, head, session.sandbox.sources)
        parts = [message]
        printed = _cap_output(session.output)
        if printed:
            parts.append("output before the failure:")
            parts.append(printed[:MAX_RESULT_CHARS])
        if "tool call limit reached" in message:
            parts.append(
                "The counts above are the tools this program called. Reduce the loop, or "
                "hand the heavy part to `await bash(...)`, which has its own budget."
            )
        footer = self._footer(session, reset_names, None, timeout, cell_label, False)
        if footer:
            parts.append(footer)
        return "\n".join(parts)

    def _footer(
        self,
        session: Any,
        reset_names: list[str],
        elapsed: float | None,
        timeout: float,
        cell_label: str,
        structured: bool = False,
    ) -> str:
        from ctx.code.tools.repl.sandbox.state import footer

        try:
            line = footer(session.namespace(), limit=STATE_LIMIT)
        except Exception:  # noqa: BLE001 - a footer must never fail a successful run
            line = ""
        if line and cell_label.startswith("cell:"):
            line = f"{cell_label} · {line}"
        notes: list[str] = []
        if elapsed is not None:
            notes.append(f"time {elapsed:.1f}s/{timeout:g}s")
        else:
            notes.append(f"clock {timeout:g}s")
        imports = getattr(session, "import_seconds", 0.0)
        if imports >= 0.05:
            notes.append(f"import {imports:.1f}s")
        packages = getattr(session, "approved_packages", None) or getattr(
            session.sandbox, "extra_packages", []
        )
        if packages:
            notes.append(f"pkgs: {', '.join(packages)}")
        if reset_names:
            notes.append(f"reset {len(reset_names)} names")
        if structured:
            notes.append("data")
        evicted = getattr(session, "evicted", None) or []
        if evicted:
            notes.append(
                f"NAMESPACE TRIMMED: dropped {', '.join(evicted[:3])} — decide what to keep"
            )
        meta = " · ".join(notes)
        return f"{line}\n{meta}" if line else meta

    def _render(self, value: Any, output: str) -> str:
        parts: list[str] = []
        capped = _cap_output(output)
        if capped:
            parts.append(capped)
        if value is None and not parts:
            return ""
        if value is not None:
            parts.append(value if isinstance(value, str) else _dump(value))
        text = "\n".join(parts)
        if len(text) > MAX_RESULT_CHARS:
            text = _cut(text)
        return text

    @staticmethod
    def _next_cell(session: Any) -> int:
        """The id this run will have: cells so far, plus the one it is becoming."""
        return len(session.cells()) + 1

    # -- the session ------------------------------------------------------------

    def _ensure_session(self) -> Any:
        from ctx.code.tools.repl.sandbox.session import Session

        session = self._session
        if session is not None and self._session_key != self.session_key:
            session = None
        if session is None:
            limits = Limits(
                seconds=DEFAULT_TIMEOUT_S,
                max_steps=0,  # no hidden step wall: only the chosen clock stops a run
                max_output=64_000,
                max_tool_calls=40,
            )
            bindings = self._bindings()
            session = Session(Sandbox(tools=bindings, limits=limits), max_namespace_bytes=0)
            self._session = session
            self._session_key = self.session_key
            self._bound_names = frozenset(bindings)
            self._sync_extras(session, bindings)
        else:
            names = frozenset(tool.name for tool in self._callable_tools())
            if names != self._bound_names:
                bindings = self._bindings()
                session.rebind(bindings)
                self._bound_names = frozenset(bindings)
                self._sync_extras(session, bindings)
        return session

    def _sync_extras(self, session: Any, bindings: dict[str, Any]) -> None:
        """Publish the ``tools`` namespace, hooks and the catalog-search hook."""
        tools = self._callable_tools()
        self._tool_by_name = {tool.name: tool for tool in tools}
        session.set_module("tools", session.sandbox.tool_module().attrs)
        session.sandbox.tool_catalog = lambda query, limit: catalog.search_catalog(
            tools, query, limit
        )
        session.sandbox.hooks = ToolHooks(before=self._before_tool, after=self._after_tool)

    def _before_tool(self, invocation: Any) -> None:
        tool = self._tool_by_name.get(invocation.path)
        if tool is None:
            return
        if not self._allowed(tool, invocation.kwargs):
            raise PermissionError(
                f"{tool.name} needs approval, so a script cannot call it; "
                f"call {tool.name} directly instead"
            )
        trace = self._trace
        if trace is not None:
            trace.tool_call(tool.name, invocation.kwargs)

    def _after_tool(self, invocation: Any, outcome: Any) -> None:
        tool = self._tool_by_name.get(invocation.path)
        trace = self._trace
        if tool is not None and trace is not None:
            value = outcome.value
            size = len(value) if isinstance(value, str) else len(str(value or ""))
            trace.tool_done(tool.name, size, ok=outcome.status == "success")

    # -- tool bindings ---------------------------------------------------------

    def _callable_tools(self) -> list[BaseTool]:
        source = self.tool_source
        tools: list[BaseTool]
        if callable(source):
            try:
                tools = list(source())
            except Exception:  # noqa: BLE001 - a broken source must not break the program
                tools = []
        else:
            # Registered tools minus the parent-only ones (swarm, board), which belong to the
            # top-level agent. A session that wires this tool supplies its own live list.
            parent_only = get_parent_only_tools()
            tools = [tool for name, tool in get_all_tools().items() if name not in parent_only]
        return [
            tool for tool in tools if tool.name not in NOT_CALLABLE and tool.name.isidentifier()
        ]

    def _bindings(self) -> dict[str, Any]:
        bindings: dict[str, ToolSpec] = {}
        for tool in self._callable_tools():
            entry = catalog.build_catalog([tool])[0]
            signature = f"{entry.name}({', '.join(entry.params)})"
            bindings[tool.name] = ToolSpec(
                name=tool.name,
                fn=self._binding(tool),
                description=getattr(tool, "description", "") or "",
                signature=signature,
                async_=True,
                idempotent=not getattr(tool, "mutating", True),
            )
        return bindings

    def _binding(self, tool: BaseTool):
        async def call(**kwargs: Any) -> Any:
            try:
                params = tool.params(**kwargs)
            except ValidationError as exc:
                raise ValueError(f"{tool.name}: bad arguments: {_first_line(str(exc))}") from None
            result = await _execute(tool, params, self._cancel)
            if not result.success:
                raise RuntimeError(f"{tool.name} failed: {result.result}")
            payload = result.structured if result.structured is not None else result.result
            return _clip(payload)

        call.__name__ = tool.name
        return call

    def _allowed(self, tool: BaseTool, arguments: dict) -> bool:
        gate = self.permission
        try:
            decision = (
                gate(tool, arguments) if callable(gate) else check_permission(tool, arguments)
            )
        except Exception:  # noqa: BLE001 - a broken gate denies rather than allows
            return False
        return decision == PermissionDecision.ALLOW


async def _execute(tool: BaseTool, params: BaseModel, cancel_event: asyncio.Event | None):
    """Call a tool, passing cancel_event only when its signature accepts it."""
    try:
        return await tool.execute(params, cancel_event=cancel_event)
    except TypeError:
        return await tool.execute(params)


def _result_text(result: ToolResult) -> str:
    payload = result.structured if result.structured is not None else result.result
    return payload if isinstance(payload, str) else str(payload or "")


def _cap_output(output: str) -> str:
    """Keep the head and the tail of printed output, with a pointer to what was omitted."""
    text = output.rstrip()
    if not text:
        return ""
    lines = text.splitlines()
    limit = OUTPUT_HEAD_LINES + OUTPUT_TAIL_LINES
    if len(lines) <= limit:
        return text
    omitted = len(lines) - limit
    return (
        "\n".join(lines[:OUTPUT_HEAD_LINES])
        + f"\n… {omitted} more lines, kept in cell output …\n"
        + "\n".join(lines[-OUTPUT_TAIL_LINES:])
    )


def _cut(text: str) -> str:
    """Keep the head and the tail: the end of a log says more than the middle of it."""
    head = MAX_RESULT_CHARS * 3 // 4
    tail = MAX_RESULT_CHARS - head
    omitted = len(text) - MAX_RESULT_CHARS
    return (
        f"{text[:head]}\n… {omitted} chars omitted; return less, or keep the rest in a name "
        f"and read it back in slices …\n{text[-tail:]}"
    )


def _dump(value: Any) -> str:
    try:
        return json.dumps(value, default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(value)


def _clip(payload: Any) -> Any:
    """Keep one tool result from drowning the program that called it."""
    if isinstance(payload, str) and len(payload) > MAX_TOOL_CHARS:
        return f"{payload[:MAX_TOOL_CHARS]}\n… truncated {len(payload) - MAX_TOOL_CHARS} chars"
    return payload


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0] if text.strip() else text
