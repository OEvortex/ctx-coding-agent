"""``run_python``: guest programs, the tool boundary, and the permission gate."""

from __future__ import annotations

import asyncio

import pytest
from ctx.agent.tools.base import BaseTool, ToolResult
from ctx.code.tools.run_python import NOT_CALLABLE, RunPythonParams, RunPythonTool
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
    assert body(result).splitlines()[1].startswith("state: ")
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
        "try:\n"
        "    out = await bash(command='make')\n"
        "except Exception as exc:\n"
        "    out = 'skipped'\nout",
    )
    assert result.success
    assert body(result).splitlines()[0] == "skipped"


def test_tool_failure_surfaces_as_a_catchable_exception():
    tool = build(FailingStub())
    result = run(tool, "await web(text='x')")
    assert not result.success
    assert "rate limited (429)" in (result.result or "")
    recovered = run(tool, "try:\n    await web(text='x')\nexcept Exception as exc:\n    str(exc)")
    assert recovered.success
    assert "rate limited" in (recovered.result or "")


def test_refused_syntax_names_the_construct_and_the_alternative():
    tool = build(ReadStub())
    result = run(tool, "def f(a, /):\n    return a")
    assert not result.success
    assert "positional-only parameters are not supported" in (result.result or "")
    assert "Not supported" in (result.result or "")


def test_runtime_errors_keep_the_guest_type():
    tool = build(ReadStub())
    result = run(tool, "{}['missing']")
    assert not result.success
    assert "KeyError" in (result.result or "")


def test_printed_output_comes_back_with_the_value():
    tool = build(ReadStub())
    result = run(tool, "print('working on it')\n40 + 2")
    assert result.success
    assert "working on it" in (result.result or "")
    assert "42" in (result.result or "").splitlines()
    assert "time " in (result.result or "")


def test_chosen_timeout_stops_a_runaway_program_at_a_visible_line():
    tool = build(ReadStub())
    result = run(tool, "total = 0\nwhile True:\n    total += 1", timeout_s=0.2)
    assert not result.success
    assert "your chosen timeout of 0.2s" in (result.result or "")
    assert "line 3" in (result.result or "")


def test_large_tool_output_is_clipped_before_the_guest_uses_it():
    class BigStub(BaseTool):
        name = "read"
        params = StubParams

        async def execute(self, params: StubParams, cancel_event=None) -> ToolResult:
            return ToolResult(success=True, result="x" * 50_000)

    tool = build(BigStub())
    result = run(tool, "page = await read(path='big.txt')\n(page[:5], len(page), page[-40:])")
    assert result.success
    assert "truncated" in (result.result or "")


def test_itself_and_interactive_tools_are_never_callable():
    class AskStub(BaseTool):
        name = "ask_user"
        params = StubParams

        async def execute(self, params: StubParams, cancel_event=None) -> ToolResult:
            raise AssertionError("ask_user must never run inside a script")

    tool = build(ReadStub(), AskStub(), RunPythonTool())
    assert set(tool._bindings()) == {"read"}
    assert {"run_python", "ask_user", "swarm", "board"} <= NOT_CALLABLE


def test_ui_shows_the_commentary_and_the_code():
    tool = build(ReadStub())
    params = RunPythonParams(code="1 + 1", commentary="summarise failing tests")
    assert tool.format_call(params) == "summarise failing tests"
    assert tool.format_call(RunPythonParams(code="\n  total = 0\n  total")) == "total = 0"
    assert tool.format_preview(params) == "1 + 1"


def test_broken_tool_source_leaves_the_program_without_tools():
    tool = RunPythonTool()
    tool.tool_source = lambda: (_ for _ in ()).throw(RuntimeError("registry down"))
    result = run(tool, "'still runs'")
    assert result.success
    assert body(result).splitlines()[0] == "still runs"


@pytest.mark.parametrize("code", ["x = [1, 2]\nx[0]", "'a' + 'b'"])
def test_plain_python_still_works_without_tool_calls(code):
    tool = build(ReadStub())
    assert run(tool, code).success
