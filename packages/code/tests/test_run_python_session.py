"""``run_python`` as a persistent session: names survive calls, and the footer says so."""

from __future__ import annotations

import asyncio

from ctx.agent.tools.base import BaseTool, ToolResult
from ctx.code.tools.run_python import RunPythonParams, RunPythonTool
from ctx.core.permissions import PermissionDecision
from pydantic import BaseModel, Field


class StubParams(BaseModel):
    path: str = Field(default="")


class ReadStub(BaseTool):
    name = "read"
    params = StubParams

    async def execute(self, params: StubParams, cancel_event=None) -> ToolResult:
        return ToolResult(success=True, result=f"<contents of {params.path}>")


def build(*tools: BaseTool) -> RunPythonTool:
    tool = RunPythonTool()
    tool.tool_source = lambda: list(tools)
    tool.permission = lambda _tool, _arguments: PermissionDecision.ALLOW
    return tool


def run(tool: RunPythonTool, code: str, **kwargs) -> ToolResult:
    return asyncio.run(tool.execute(RunPythonParams(code=code, **kwargs)))


def body(result: ToolResult) -> str:
    """The rendered text of a successful result, non-optional for the type checker."""
    assert result.result is not None
    return result.result


def test_a_value_defined_in_one_call_is_there_in_the_next():
    tool = build()
    assert run(tool, "x = 41").success
    result = run(tool, "x + 1")
    assert result.success
    assert body(result).splitlines()[0] == "42"


def test_a_function_and_an_import_survive():
    tool = build(ReadStub())
    first = run(tool, "import json\ndef load(path):\n    return json.dumps({'path': path})")
    assert first.success
    second = run(tool, "load('a.py')")
    assert second.success
    assert body(second).splitlines()[0] == '{"path": "a.py"}'


def test_awaited_tool_results_stay_in_the_namespace():
    tool = build(ReadStub())
    assert run(tool, "text = await read(path='a.py')").success
    result = run(tool, "len(text)")
    assert result.success
    assert body(result).splitlines()[0] == str(len("<contents of a.py>"))


def test_the_footer_names_what_is_live():
    tool = build()
    run(tool, "rows = [{'i': i} for i in range(200)]\ncount = 7")
    result = run(tool, "count")
    assert result.success
    assert "state:" in body(result)
    assert "rows" in body(result)
    assert "2 names" in body(result)


def test_reset_clears_the_namespace_first():
    tool = build()
    run(tool, "x = 1")
    result = run(tool, "x + 1", reset=True)
    assert not result.success
    assert "x" in body(result)
    after = run(tool, "1 + 1")
    assert after.success


def test_a_failed_call_keeps_what_the_namespace_already_had():
    tool = build()
    run(tool, "kept = [1, 2, 3]")
    failed = run(tool, "kept[99]")
    assert not failed.success
    assert "state:" in body(failed)
    after = run(tool, "len(kept)")
    assert after.success
    assert body(after).splitlines()[0] == "3"


def test_printed_output_is_per_call_not_cumulative():
    tool = build()
    first = run(tool, "print('one')\n1")
    assert "one" in body(first)
    second = run(tool, "2")
    assert "one" not in body(second)


def test_two_tools_do_not_share_a_namespace():
    one, two = build(), build()
    run(one, "secret = 1")
    result = run(two, "secret")
    assert not result.success


def test_a_new_conversation_key_starts_a_new_namespace():
    tool = build()
    tool.session_key = "conversation-a"
    run(tool, "kept = 1")
    tool.session_key = "conversation-b"
    result = run(tool, "kept")
    assert not result.success
    tool.session_key = "conversation-a"
    back = run(tool, "1")
    assert back.success


def test_close_session_forgets_everything():
    tool = build()
    run(tool, "gone = 1")
    tool.close_session()
    result = run(tool, "gone")
    assert not result.success


def test_the_summary_reports_the_cell_number():
    tool = build()
    first = run(tool, "a = 1")
    second = run(tool, "b = 2")
    assert (first.ui_summary or "").startswith("c1 ·")
    assert (second.ui_summary or "").startswith("c2 ·")


def test_the_namespace_is_never_pruned():
    tool = build()
    run(tool, "small = 1")
    result = run(tool, "big = [0] * 2000000\nlen(big)")
    assert result.success
    kept = run(tool, "len(big)")
    assert kept.success
    assert body(kept).splitlines()[0] == "2000000"
    assert "dropped" not in body(kept)
