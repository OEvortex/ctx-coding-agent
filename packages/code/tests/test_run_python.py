"""``run_python``: real CPython programs, the tool boundary, and the permission gate."""

from __future__ import annotations

import asyncio

from ctx.agent.tools.base import BaseTool, ToolResult
from ctx.code.tools.run_python import RunPythonParams, RunPythonTool
from ctx.core.permissions import PermissionDecision
from pydantic import BaseModel, Field


class StubParams(BaseModel):
    path: str = Field(default="")
    command: str = Field(default="")
    text: str = Field(default="")


class ReadStub(BaseTool):
    name = "read"
    params = StubParams

    def __init__(self) -> None:
        self.calls: list[StubParams] = []

    async def execute(self, params: StubParams, cancel_event=None) -> ToolResult:
        self.calls.append(params)
        return ToolResult(success=True, result=f"<contents of {params.path}>")


class BashStub(BaseTool):
    name = "bash"
    params = StubParams
    mutating = True

    async def execute(self, params: StubParams, cancel_event=None) -> ToolResult:
        return ToolResult(success=True, result="2 failed, 3 passed in 0.4s")


class FailingStub(BaseTool):
    name = "web"
    params = StubParams

    async def execute(self, params: StubParams, cancel_event=None) -> ToolResult:
        return ToolResult(success=False, result="rate limited (429)")


class StructuredStub(BaseTool):
    name = "search"
    params = StubParams

    async def execute(self, params: StubParams, cancel_event=None) -> ToolResult:
        return ToolResult(
            success=True, result="rows: 2", structured={"rows": [{"line": 1}, {"line": 2}]}
        )


def build(
    *tools: BaseTool, decision: PermissionDecision = PermissionDecision.ALLOW
) -> RunPythonTool:
    tool = RunPythonTool()
    tool.tool_source = lambda: list(tools)
    tool.permission = lambda _tool, _arguments: decision
    return tool


def run(tool: RunPythonTool, code: str, **kwargs) -> ToolResult:
    return asyncio.run(tool.execute(RunPythonParams(code=code, **kwargs)))


def body(result: ToolResult) -> str:
    """The rendered text of a successful result, non-optional for the type checker."""
    assert result.result is not None
    return result.result


def test_program_calls_tools_and_returns_one_value():
    read, bash = ReadStub(), BashStub()
    tool = build(read, bash)
    result = run(
        tool,
        "first = await read(path='a.py')\n"
        "second = await read(path='b.py')\n"
        "out = await bash(command='pytest -q')\n"
        "{'files': [first, second], 'passing': 'passed' in out}",
        commentary="combine two reads",
    )
    assert result.success
    assert body(result).splitlines()[0] == (
        '{"files": ["<contents of a.py>", "<contents of b.py>"], "passing": true}'
    )
    assert "state: " in body(result)
    assert [call.path for call in read.calls] == ["a.py", "b.py"]
    assert (result.ui_summary or "").startswith("c1 · 4 lines")


def test_structured_results_reach_the_guest_not_the_rendered_text():
    tool = build(StructuredStub())
    result = run(tool, "page = await search(text='needle')\nlen(page['rows'])")
    assert result.success
    assert body(result).splitlines()[0] == "2"


def test_prompted_tool_is_refused_inside_a_script():
    tool = build(BashStub(), decision=PermissionDecision.PROMPT)
    result = run(tool, "await bash(command='rm -rf build')")
    assert not result.success
    assert "needs approval" in (result.result or "")
    assert "call bash directly" in (result.result or "")


def test_a_refusal_is_catchable_so_the_program_can_degrade():
    tool = build(BashStub(), decision=PermissionDecision.PROMPT)
    result = run(
        tool,
        "try:\n    out = await bash(command='make')\nexcept Exception:\n    out = 'skipped'\nout",
    )
    assert result.success
    assert body(result).splitlines()[0] == "skipped"


def test_tool_failure_surfaces_as_a_catchable_exception():
    tool = build(FailingStub())
    result = run(tool, "await web(text='x')")
    assert not result.success
    assert "rate limited (429)" in (result.result or "")
    recovered = run(
        tool, "try:\n    await web(text='x')\nexcept Exception as exc:\n    out = str(exc)\nout"
    )
    assert recovered.success
    assert "rate limited" in (recovered.result or "")


def test_real_python_has_no_import_allowlist():
    tool = build()
    result = run(
        tool,
        "import os, sys, json, subprocess\n"
        "out = subprocess.run([sys.executable, '-c', 'print(6 * 7)'], "
        "capture_output=True, text=True)\n"
        "{'cwd': bool(os.getcwd()), 'child': out.stdout.strip()}",
    )
    assert result.success
    assert '"child": "42"' in body(result)


def test_tools_namespace_matches_a_bare_tool_call():
    tool = build(ReadStub())
    first = run(tool, "await read(path='a.py')")
    second = run(tool, "await tools.read(path='a.py')")
    assert first.success and second.success
    assert body(first).splitlines()[0] == body(second).splitlines()[0]


def test_dynamic_tools_access_is_refused_before_execution():
    tool = build(ReadStub())
    result = run(tool, "tools['read'](path='a.py')")
    assert not result.success
    assert "tools must be called by static name" in (result.result or "")
