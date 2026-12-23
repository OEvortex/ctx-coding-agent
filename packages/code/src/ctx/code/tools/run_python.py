"""``run_python`` — a persistent Python program where every session tool is an async function.

Two things make this tool worth its context. The first is the namespace: a script runs in
the same session as the one before it, so `rows = await read(...)` in one call is still
`rows` in the next, and helpers written once keep working. Every result ends with a
``state:`` footer naming what is live, so the model can reuse what it already built
instead of re-deriving it.

The second is context: a task that needs three tool results combined should not put three
raw outputs into the conversation. The program calls the tools, keeps the intermediate
text inside the sandbox, and returns one value.

Tool calls made from inside a program are governed exactly like calls the model makes
directly: the permission gate runs first, and anything that would prompt the user is
refused inside the script with a message saying to call the tool directly instead. A
script is a way to batch the calls the session is already allowed to make, never a way
around the gate.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from sandbox import Limits, Sandbox
from sandbox.errors import SandboxLimitError, SandboxRuntimeError, SandboxSyntaxError

from ctx.agent.tools import get_all_tools, get_parent_only_tools
from ctx.agent.tools.base import BaseTool, ToolResult
from ctx.code.live import RunTrace
from ctx.code.tools.grammars import constrained
from ctx.core.permissions import PermissionDecision, check_permission

#: Result text the model reads back.
MAX_RESULT_CHARS = 40_000
#: One tool result as the guest program sees it, so a single read cannot drown the program.
MAX_TOOL_CHARS = 30_000
#: Wall-clock budget of one call: generous, because a program may be waiting on a real
#: command through ``bash``. The underlying tool owns its own timeout.
DEFAULT_TIMEOUT_S = 60.0
MAX_TIMEOUT_S = 600.0
#: Tools a program may not call: itself, anything interactive, and anything that
#: starts another agent conversation.
NOT_CALLABLE = frozenset({"run_python", "codemode", "ask_user", "swarm", "board", "tool_search"})
#: Names in the footer: enough to remind the model of what it built, short enough to be free.
STATE_LIMIT = 6


class RunPythonParams(BaseModel):
    code: str = Field(
        description=(
            "The Python program to run. The value of its last expression is returned. "
            "Names it defines persist for the next call in this session."
        )
    )
    commentary: str = Field(
        default="",
        description=(
            "A 3-6 word note on what this program does, shown in the UI in place of the "
            "code, e.g. 'summarise failing tests'."
        ),
    )
    timeout_s: float = Field(
        default=DEFAULT_TIMEOUT_S,
        description="Wall-clock budget in seconds; the run is stopped when it passes.",
    )
    reset: bool = Field(
        default=False,
        description="Drop every name in the session namespace before running, for a clean slate.",
    )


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
        "`hits = await search(pattern='def ')`, `out = await bash(command='pytest -q')`), and "
        "only the last expression's value enters the chat. Reach for it as soon as a step "
        "needs two or more results combined — read the files a search found, count what tests "
        "failed, parse a log, walk a directory — because the intermediate output stays inside "
        "the program. The namespace persists across calls: names, imports and helpers are "
        "still there next time, and each result ends with a `state:` line listing what is "
        "live. Example: `hits = await search(pattern='TODO', path='src')` then "
        "`len(hits.splitlines())`. No imports outside a fixed stdlib allowlist "
        "(`json`, `re`, `math`, `datetime`, "
        "`collections`, `itertools`, `statistics`…), and no files or network except through "
        "tools. Match statements, generators and `except*` work. Bounds: `timeout_s` (60 s), "
        "64 KB of printed output, 40 tool calls; the namespace is pruned of oversized values."
    )

    #: Wiring surface the runtime fills in when this tool is the session's code tool
    #: (``ctx.agent.runtime._wire_codemode``): the live tool list, the extension bus,
    #: the permission gate and the conversation's identity. Left empty, the tool falls
    #: back to the global registry and ``ctx.core.permissions.check_permission``.
    tool_source: Callable[[], list[BaseTool]] | None = None
    extensions: Any = None
    permission: Callable[[BaseTool, dict], Any] | None = None
    session_key: str | None = None

    def __init__(self) -> None:
        self._session: Any = None
        self._session_key: str | None = None
        self._bound_names: frozenset[str] = frozenset()
        self._cancel: asyncio.Event | None = None
        self._trace: RunTrace | None = None
        self._live_trace: RunTrace | None = None
        self._busy = False

    def refresh(self) -> None:
        """Nothing to rebuild: the description names no tools, so no stale catalog."""
        return None

    def close_session(self) -> None:
        """Forget the namespace: the conversation this tool served is over."""
        self._session = None
        self._session_key = None
        self._bound_names = frozenset()

    def format_call(self, params: RunPythonParams) -> str:
        note = params.commentary.strip()
        if note:
            return note
        first = next((line.strip() for line in params.code.splitlines() if line.strip()), "")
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
        reset_names: list[str] = []
        if params.reset:
            reset_names = session.reset()
        session.sandbox.limits.seconds = min(MAX_TIMEOUT_S, max(0.1, params.timeout_s))
        # The live view: the run gets a row in the session's shell page, fed as it happens.
        trace = RunTrace(
            label=self.format_call(params), code=params.code, cell=self._next_cell(session)
        )
        trace.on_stop(session.stop)
        session.sandbox.write = trace.printed
        self._trace = trace
        self._live_trace = trace
        started = time.monotonic()
        try:
            value = await session.run(params.code)
        except SandboxSyntaxError as exc:
            trace.result(f"{exc}")
            trace.finish("failed", 0, "syntax")
            return self._failure(
                f"{exc}. Supported: assignments, if/while/for, match, functions, classes, "
                "generators, async generators, comprehensions, f-strings, "
                "try/except/except*, with, async with, global/nonlocal, del, imports "
                "from the allowlist. Not supported: type aliases, positional-only "
                "parameters."
            )
        except SandboxLimitError as exc:
            failure = self._partial(str(exc), params, session, reset_names)
            trace.result(failure)
            trace.finish("failed", len(failure), "stopped")
            return self._failure(failure)
        except SandboxRuntimeError as exc:
            failure = self._partial(str(exc), params, session, reset_names)
            trace.result(failure)
            trace.finish("failed", len(failure), "error")
            return self._failure(failure)
        except asyncio.CancelledError:
            raise
        finally:
            self._trace = None
        elapsed_ms = int((time.monotonic() - started) * 1000)
        body = self._render(value, session.output)
        footer = self._footer(session, reset_names)
        if footer:
            body = f"{body}\n{footer}" if body else footer
        cells = len(session.cells())
        trace.result(body)
        trace.finish("done", len(body), f"{elapsed_ms} ms · {len(session.names())} names")
        return ToolResult(
            success=True,
            result=body,
            structured=value,
            ui_summary=(
                f"c{cells} · {params.code.count(chr(10)) + 1} lines · {elapsed_ms} ms · "
                f"{len(body)} chars · {len(session.names())} names"
            ),
            ui_details=body if len(body) <= 2_000 else body[:2_000] + "…",
            ui_data={"cell": cells, "names": len(session.names())},
        )

    def _failure(self, message: str) -> ToolResult:
        return ToolResult(success=False, result=message)

    def _partial(
        self, message: str, params: RunPythonParams, session: Any, reset_names: list[str]
    ) -> str:
        """A failed run keeps its namespace: say so, and keep what it printed."""
        if "stopped by the host" in message:
            message = (
                "KeyboardInterrupt: the user stopped this run from the shell page. "
                "Everything defined before it is intact."
            )
        parts = [message]
        printed = session.output.rstrip()
        if printed:
            parts.append("output before the failure:")
            parts.append(printed[:MAX_RESULT_CHARS])
        if isinstance(message, str) and "exceeded" in message:
            parts.append(
                "The namespace is unchanged, so everything earlier calls defined is still "
                "live. Split the work, or hand the heavy part to `await bash(...)`, which "
                "has its own budget."
            )
        footer = self._footer(session, reset_names)
        if footer:
            parts.append(footer)
        return "\n".join(parts)

    def _footer(self, session: Any, reset_names: list[str]) -> str:
        from sandbox.state import footer

        try:
            line = footer(session.namespace(), limit=STATE_LIMIT)
        except Exception:  # noqa: BLE001 - a footer must never fail a successful run
            line = ""
        notes: list[str] = []
        if reset_names:
            notes.append(f"reset {len(reset_names)} names")
        evicted = getattr(session, "evicted", None) or []
        if evicted:
            notes.append(f"dropped {', '.join(evicted[:3])} to stay small")
        if notes:
            prefix = f"({'; '.join(notes)})"
            line = f"{line}  {prefix}" if line else prefix
        return line

    def _render(self, value: Any, output: str) -> str:
        parts: list[str] = []
        if output.strip():
            parts.append(output.rstrip())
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
        from sandbox.session import Session

        session = self._session
        if session is not None and self._session_key != self.session_key:
            session = None
        if session is None:
            limits = Limits(
                seconds=DEFAULT_TIMEOUT_S,
                max_steps=2_000_000,
                max_output=64_000,
                max_tool_calls=40,
            )
            session = Session(Sandbox(tools=self._bindings(), limits=limits))
            self._session = session
            self._session_key = self.session_key
            self._bound_names = frozenset(self._bindings().keys())
        else:
            names = frozenset(tool.name for tool in self._callable_tools())
            if names != self._bound_names:
                session.rebind(self._bindings())
                self._bound_names = names
        return session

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
        return {tool.name: self._binding(tool) for tool in self._callable_tools()}

    def _binding(self, tool: BaseTool):
        async def call(**kwargs: Any) -> Any:
            try:
                params = tool.params(**kwargs)
            except ValidationError as exc:
                raise ValueError(f"{tool.name}: bad arguments: {_first_line(str(exc))}") from None
            if not self._allowed(tool, kwargs):
                raise PermissionError(
                    f"{tool.name} needs approval, so a script cannot call it; "
                    f"call {tool.name} directly instead"
                )
            trace = self._trace
            if trace is not None:
                trace.tool_call(tool.name, kwargs)
            result = await _execute(tool, params, self._cancel)
            if trace is not None:
                trace.tool_done(tool.name, len(_result_text(result)), ok=bool(result.success))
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
