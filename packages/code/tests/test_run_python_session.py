"""``run_python`` as a persistent CPython session: names survive calls, and the footer says so."""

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


def run(tool: RunPythonTool, code: str = "", **kwargs) -> ToolResult:
    return asyncio.run(tool.execute(RunPythonParams(code=code, **kwargs)))


def body(result: ToolResult) -> str:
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
    result = run(tool, "text")
    assert result.success
    assert body(result).splitlines()[0] == "<contents of a.py>"


def test_state_footer_lists_live_names():
    tool = build()
    assert run(tool, "rows = [1, 2, 3]\ncount = len(rows)").success
    result = run(tool, "count")
    assert result.success
    text = body(result)
    assert "state: " in text
    assert "rows=3 items" in text
    assert "count=int" in text
    assert "2 names" in text


def test_targeted_reset_drops_only_named_values():
    tool = build()
    assert run(tool, "rows = [1, 2]\nhits = 3\nexpensive = 'keep me'").success
    result = run(tool, "expensive", reset=["rows", "hits"])
    assert result.success
    assert "keep me" in body(result)
    assert "reset 2 names" in body(result)
    assert not run(tool, "rows").success
    assert "hits" not in "\n".join(run(tool, "state()").result or "")


def test_guest_reset_builtin_drops_specific_names():
    tool = build()
    assert run(tool, "a = 1\nb = 2\nc = 3").success
    result = run(tool, "reset('a', 'b')\nc")
    assert result.success
    assert body(result).splitlines()[0] == "3"
    assert not run(tool, "a").success


def test_underscore_holds_the_last_result():
    tool = build()
    assert "42" in body(run(tool, "40 + 2"))
    result = run(tool, "_ + 1")
    assert result.success
    assert body(result).splitlines()[0] == "43"


def test_named_cells_run_rerun_edit_and_delete_with_provenance():
    tool = build()
    first = run(tool, "rows = [1, 2]\ncount = len(rows)\ncount", cell="load_rows")
    assert first.success
    assert "cell:load_rows" in body(first)
    assert (first.ui_summary or "").startswith("cell:load_rows")
    assert first.ui_data and first.ui_data["cell"] == "cell:load_rows"

    introspect = run(tool, "state()")
    assert "cell:load_rows" in body(introspect)
    assert "count" in body(introspect)

    again = run(tool, run_cell="load_rows")
    assert again.success
    assert body(again).splitlines()[0] == "2"

    edited = run(tool, "rows = [1, 2, 3]\ncount = len(rows)\ncount", run_cell="load_rows")
    assert edited.success
    assert body(edited).splitlines()[0] == "3"
    assert "cell:load_rows" in body(edited)

    kept = run(tool, "other = 99")
    assert kept.success
    deleted = run(tool, delete_cell="load_rows")
    assert deleted.success
    assert "deleted cell:load_rows" in body(deleted)
    assert "rows" in body(deleted)
    assert not run(tool, "rows").success
    assert run(tool, "other").success
    assert not run(tool, run_cell="load_rows").success


def test_a_failed_cell_rolls_the_namespace_back():
    tool = build()
    assert run(tool, "before = 1").success
    failed = run(tool, "new_name = 2\n1 / 0")
    assert not failed.success
    assert not run(tool, "new_name").success
    assert run(tool, "before").success


def test_session_history_records_cells():
    tool = build()
    assert run(tool, "a = 1").success
    assert run(tool, "a + 1").success
    history = tool._session.history() if tool._session is not None else ""
    assert "c1 ok" in history
    assert "c2 ok" in history
    assert "-> 2" in history
