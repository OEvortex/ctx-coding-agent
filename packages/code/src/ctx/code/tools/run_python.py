"""``run_python`` — a Python program in the sandbox with every session tool as an async function.

The point is context: a task that needs three tool results combined should not put three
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
from ctx.core.permissions import PermissionDecision, check_permission

#: Result text the model reads back.
MAX_RESULT_CHARS = 40_000
#: One tool result as the guest program sees it, so a single read cannot drown the program.
MAX_TOOL_CHARS = 30_000
#: Tools a program may not call: itself, anything interactive, and anything that
#: starts another agent conversation.
NOT_CALLABLE = frozenset({"run_python", "codemode", "ask_user", "swarm", "board", "tool_search"})


class RunPythonParams(BaseModel):
    code: str = Field(
        description="The Python program to run. The value of its last expression is returned."
    )
    commentary: str = Field(
        default="",
        description=(
            "A 3-6 word note on what this program does, shown in the UI in place of the "
            "code, e.g. 'summarise failing tests'."
        ),
    )
    timeout_s: float = Field(
        default=8.0, description="Wall-clock budget in seconds; the run is stopped when it passes."
    )


class RunPythonTool(BaseTool):
    name = "run_python"
    tool_icon = "λ"
    params = RunPythonParams
    #: A program can call a mutating tool, so the gate has to run for the program.
    mutating = True
    parallel_safe = False
    prompt_guidelines = (
        "Use `run_python` when one answer needs several tool results combined "
        "(search-then-read across files, summarising a build log): the raw output stays "
        "inside the sandbox and only the value you return is sent.",
    )
    description = (
        "Run a Python program in a sandbox where every other tool is an async function: "
        "`files = await read(path='a.py')`, `out = await bash(command='pytest -q')`. The "
        "value of the last expression is returned, so join, filter and summarise tool "
        "output inside the program instead of reading it into the conversation. No imports "
        "outside a fixed stdlib allowlist (`json`, `re`, `math`, `datetime`, `collections`, "
        "`itertools`, `statistics`…), and no files or network except through tools. Match "
        "statements, generators and `except*` work. Bounds: "
        "`timeout_s` (8 s), 64 KB of printed output, 40 tool calls."
    )

    #: Wiring surface the runtime fills in when this tool is the session's code tool
    #: (``ctx.agent.runtime._wire_codemode``): the live tool list, the extension bus and
    #: the permission gate. Left empty, the tool falls back to the global registry and
    #: ``ctx.core.permissions.check_permission``.
    tool_source: Callable[[], list[BaseTool]] | None = None
    extensions: Any = None
    permission: Callable[[BaseTool, dict], Any] | None = None

    def refresh(self) -> None:
        """Nothing to rebuild: the description names no tools, so no stale catalog."""
        return None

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
        bindings = self._bindings(cancel_event)
        limits = Limits(
            seconds=max(0.1, params.timeout_s),
            max_steps=2_000_000,
            max_output=64_000,
            max_tool_calls=40,
        )
        sandbox = Sandbox(tools=bindings, limits=limits)
        started = time.monotonic()
        try:
            value = await sandbox.run(params.code)
        except SandboxSyntaxError as exc:
            return self._failure(
                f"{exc}. Supported: assignments, if/while/for, match, functions, classes, "
                "generators, async generators, comprehensions, f-strings, "
                "try/except/except*, with, async with, global/nonlocal, del, imports "
                "from the allowlist. Not supported: type aliases, positional-only "
                "parameters."
            )
        except SandboxLimitError as exc:
            return self._failure(f"{exc} (budget: {params.timeout_s:g} s)")
        except SandboxRuntimeError as exc:
            return self._failure(str(exc))
        except asyncio.CancelledError:
            raise
        elapsed_ms = int((time.monotonic() - started) * 1000)
        body = self._render(value, sandbox.output)
        lines = params.code.count("\n") + 1
        return ToolResult(
            success=True,
            result=body,
            structured=value,
            ui_summary=f"{lines} lines · {elapsed_ms} ms · {len(body)} chars",
            ui_details=body if len(body) <= 2_000 else body[:2_000] + "…",
        )

    def _failure(self, message: str) -> ToolResult:
        return ToolResult(success=False, result=message)

    def _render(self, value: Any, output: str) -> str:
        parts: list[str] = []
        if output.strip():
            parts.append(output.rstrip())
        if value is None and not parts:
            return "(no value: the program ended without a last expression)"
        if value is not None:
            parts.append(value if isinstance(value, str) else _dump(value))
        text = "\n".join(parts)
        if len(text) > MAX_RESULT_CHARS:
            kept = text[:MAX_RESULT_CHARS]
            text = (
                f"{kept}\n… truncated {len(text) - MAX_RESULT_CHARS} chars; return less next time"
            )
        return text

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

    def _bindings(self, cancel_event: asyncio.Event | None) -> dict[str, Any]:
        return {tool.name: self._binding(tool, cancel_event) for tool in self._callable_tools()}

    def _binding(self, tool: BaseTool, cancel_event: asyncio.Event | None):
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
            result = await _execute(tool, params, cancel_event)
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
