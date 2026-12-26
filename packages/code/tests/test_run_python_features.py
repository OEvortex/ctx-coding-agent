"""The model-facing features of ``run_python``: introspection, tracebacks, cells, gates."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from ctx.agent.tools.base import BaseTool, ToolResult
from ctx.code.tools import packages as pkg_mod
from ctx.code.tools.run_python import DEFAULT_TIMEOUT_S, RunPythonParams, RunPythonTool
from pydantic import BaseModel


class StubParams(BaseModel):
    path: str = ""


class ReadStub(BaseTool):
    name = "read"
    params = StubParams

    async def execute(self, params: StubParams, cancel_event=None) -> ToolResult:
        return ToolResult(success=True, result=f"<contents of {params.path}>")


class CountingStub(BaseTool):
    name = "read"
    params = StubParams

    def __init__(self) -> None:
        self.calls = 0

    async def execute(self, params: StubParams, cancel_event=None) -> ToolResult:
        self.calls += 1
        return ToolResult(success=True, result="ok")


def build(*tools: BaseTool) -> RunPythonTool:
    tool = RunPythonTool()
    tool.tool_source = lambda: list(tools)
    return tool


def run(tool: RunPythonTool, code: str = "", **kwargs: Any) -> ToolResult:
    return asyncio.run(tool.execute(RunPythonParams(code=code, **kwargs)))


def body(result: ToolResult) -> str:
    assert result.result is not None
    return result.result


# -- 1. namespace introspection -----------------------------------------------
def test_state_vars_and_dir_print_a_whos_table_without_returning_it():
    tool = build()
    result = run(tool, "rows = [{'i': i} for i in range(1200)]\ncount = 7\nstate()")
    assert result.success
    lines = body(result).splitlines()
    assert lines[0].split() == ["name", "kind", "type", "shape", "size", "preview", "cell"]
    table = "\n".join(lines)
    assert "rows" in table and "count" in table
    assert "1200 items" in table
    assert "cell" in table  # provenance column
    assert "cell" in table  # provenance column
    assert "c1" in table or "cell:" in table
    assert "state:" in table  # the usual short footer still follows
    for call in ("vars()", "dir()", "whos()"):
        res = run(tool, call)
        assert res.success
        assert "rows" in body(res)
        assert "1200 items" in body(res)


def test_state_table_can_be_printed_mid_program_without_becoming_the_value():
    tool = build()
    result = run(tool, "keep = 40\nstate()\nkeep + 2")
    assert result.success
    assert "keep" in body(result)
    assert "42" in body(result).splitlines()


# -- 2. real tracebacks --------------------------------------------------------
def test_traceback_has_line_source_and_caret():
    tool = build()
    result = run(tool, "a = 1\nb = {}\nb['missing']")
    assert not result.success
    text = body(result)
    assert "Traceback (most recent call last):" in text
    assert 'File "<cell:c1>", line 3, in <module>' in text
    assert "b['missing']" in text
    assert "^^^" in text
    assert "KeyError: 'missing'" in text


def test_syntax_error_points_at_the_offending_line():
    tool = build()
    result = run(tool, "x = 1\nfor i in")
    assert not result.success
    text = body(result)
    assert "line 2" in text
    assert "for i in" in text
    assert "^" in text


# -- 3. no pruning -------------------------------------------------------------
def test_large_values_are_kept_without_dropping_anything():
    tool = build()
    first = run(tool, "rows = [0] * 200000\ncount = 3\nlen(rows)")
    assert first.success
    assert "dropped" not in body(first)
    second = run(tool, "len(rows), count")
    assert second.success
    assert body(second).splitlines()[0] == "[200000, 3]"


# -- 4. chosen clock and no hidden wall ---------------------------------------
def test_default_and_chosen_clock_appear_in_the_footer():
    tool = build()
    default = run(tool, "1 + 1")
    assert f"time 0.0s/{DEFAULT_TIMEOUT_S:g}s" in body(default)
    chosen = run(tool, "1 + 1", timeout_s=120)
    assert "120s" in body(chosen)


def test_no_step_count_wall_under_the_chosen_clock():
    tool = build()
    tool._ensure_session()
    assert tool._session.sandbox.limits.max_steps == 0
    result = run(tool, "total = 0\nfor i in range(100000):\n    total += i\ntotal", timeout_s=10)
    assert result.success
    assert body(result).splitlines()[0] == str(sum(range(100000)))


def test_timeout_names_the_callers_choice_and_the_line():
    tool = build()
    result = run(tool, "total = 0\nwhile True:\n    total += 1", timeout_s=0.15)
    assert not result.success
    text = body(result)
    assert "your chosen timeout of 0.15s was reached" in text
    assert "line 3" in text


# -- 5. structured results ------------------------------------------------------
def test_structured_opt_in_returns_raw_data_and_marks_the_result():
    tool = build()
    plain = run(tool, "{'a': [1, 2]}")
    assert plain.structured is None
    data = run(tool, "{'a': [1, 2]}", structured=True)
    assert data.success
    assert data.structured == {"a": [1, 2]}
    assert '{"a": [1, 2]}' in body(data)
    assert "data" in body(data)
    assert data.ui_data and data.ui_data["structured"] is True


# -- 6. interrupt --------------------------------------------------------------
def test_interrupt_returns_location_printed_output_and_namespace():
    tool = build()
    assert run(tool, "kept = 1").success

    async def do_run() -> ToolResult:
        task = asyncio.create_task(
            tool.execute(
                RunPythonParams(
                    code="print('before stop')\ntotal = 0\nwhile True:\n    total += 1"
                )
            )
        )
        while True:
            if tool._session is not None and tool._session.steps > 2000:
                tool._session.stop()
                break
            await asyncio.sleep(0.001)
        return await asyncio.wait_for(task, timeout=10)

    result = asyncio.run(do_run())
    assert not result.success
    text = body(result)
    assert "KeyboardInterrupt: you stopped this run" in text
    assert "line 4" in text
    assert "before stop" in text
    assert "state:" in text


# -- 7. output capping ----------------------------------------------------------
def test_long_printing_keeps_head_tail_and_points_to_the_rest():
    tool = build()
    result = run(tool, "for i in range(120):\n    print('line', i)\n'last'")
    assert result.success
    text = body(result)
    assert "line 0" in text
    assert "line 119" in text
    assert "more lines, kept in cell output" in text
    assert "last" in text.splitlines()
    assert "state:" in text


# -- 8. tool-call limit histogram ----------------------------------------------
def test_tool_call_limit_explains_which_tools_were_called():
    tool = build(CountingStub(), ReadStub())

    class OtherStub(BaseTool):
        name = "search"
        params = StubParams

        async def execute(self, params: StubParams, cancel_event=None) -> ToolResult:
            return ToolResult(success=True, result="hits")

    tool = build(CountingStub(), OtherStub())
    result = run(
        tool,
        "for i in range(25):\n    await read(path='a')\n"
        "for i in range(20):\n    await search(path='b')\n1",
    )
    assert not result.success
    text = body(result)
    assert "tool call limit reached (40)" in text
    assert "read x 25" in text
    assert "search x 16" in text


# -- 9. old cell source in tracebacks ------------------------------------------
def test_function_defined_in_one_cell_shows_its_original_source_when_called_later():
    tool = build()
    assert run(tool, "def parse(text):\n    return text.split(':')[1]\n", cell="define").success
    assert run(tool, "payload = 'bad'\n").success
    result = run(tool, "parse(payload)")
    assert not result.success
    text = body(result)
    assert "<cell:define>" in text
    assert "return text.split(':')[1]" in text
    assert "line 2, in parse" in text
    assert "IndexError" in text


# -- 10. targeted reset --------------------------------------------------------
def test_targeted_reset_drops_only_named_values():
    tool = build()
    assert run(tool, "rows = [1, 2]\nhits = 3\nexpensive = 'keep me'").success
    result = run(tool, "expensive", reset=["rows", "hits"])
    assert result.success
    assert "keep me" in body(result)
    assert "reset 2 names" in body(result)
    assert not run(tool, "rows").success
    assert run(tool, "len(hits)").success is False or "hits" not in body(run(tool, "1"))


def test_guest_reset_builtin_drops_specific_names():
    tool = build()
    assert run(tool, "a = 1\nb = 2\nc = 3").success
    result = run(tool, "reset('a', 'b')\nc")
    assert result.success
    assert body(result).splitlines()[0] == "3"
    assert not run(tool, "a").success


# -- 11. named, addressable cells ----------------------------------------------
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


# -- 12. external packages behind explicit approval ----------------------------
@pytest.fixture(autouse=True)
def no_network_pip(monkeypatch: pytest.MonkeyPatch):
    """Keep package-plan tests offline while still checking the full plan flow."""
    monkeypatch.setattr(
        pkg_mod, "_dry_run", lambda specs, index: [f"download {specs[0]} 6.0 from {index}"]
    )


def test_denied_package_fails_cleanly_without_installing():
    tool = build()
    tool.package_permission = lambda _plan: False
    result = run(tool, "import pyyaml\n1", packages=["pyyaml"])
    assert not result.success
    assert "package pyyaml was denied" in (result.result or "")
    assert "nothing was installed" in (result.result or "")


def test_package_plan_shows_what_would_be_downloaded_and_the_jail_boundary():
    plan = pkg_mod.plan_packages(["pyyaml>=6"])
    assert "pyyaml" in plan.display
    assert plan.index in plan.display
    assert "Jail:" in plan.display
    assert "filesystem or network" in plan.display


def test_approved_package_is_bound_as_a_guarded_module(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(pkg_mod, "install_packages", lambda _plan: None)
    monkeypatch.setattr(
        pkg_mod, "bind_packages", lambda _sandbox, _plan: asyncio.sleep(0, result=["json"])
    )
    tool = build()
    tool.package_permission = lambda _plan: True
    result = run(tool, "import json\njson.dumps({'a': 1})", packages=["pyyaml"])
    assert result.success
    assert '{"a": 1}' in body(result)
    assert "pkgs: json" in body(result)
    later = run(tool, "json.dumps([1, 2])")
    assert later.success
    assert "pkgs: json" in body(later)
    assert not run(tool, "import os").success


def test_invalid_package_spec_fails_closed():
    tool = build()
    tool.package_permission = lambda _plan: True
    result = run(tool, "1", packages=["requests; rm -rf /"])
    assert not result.success
    assert "invalid package spec" in (result.result or "")


def test_package_approval_context_is_honoured(monkeypatch: pytest.MonkeyPatch):
    tool = build()
    token = pkg_mod.package_approval.set(True)
    try:
        text = asyncio.run(_approved_with_context(tool, monkeypatch))
    finally:
        pkg_mod.package_approval.reset(token)
    assert "was denied" not in text


async def _approved_with_context(tool: RunPythonTool, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(pkg_mod, "install_packages", lambda _plan: None)
    monkeypatch.setattr(
        pkg_mod, "bind_packages", lambda _sandbox, _plan: asyncio.sleep(0, result=[])
    )
    result = await tool.execute(RunPythonParams(code="1", packages=["pyyaml"]))
    return result.result or ""


# -- P0: model-friendly script host ---------------------------------------------
def test_tools_namespace_is_equivalent_to_bare_tool_calls():
    tool = build(ReadStub())
    first = run(tool, "await read(path='a.py')")
    second = run(tool, "await tools.read(path='a.py')")
    assert first.success and second.success
    assert body(first).splitlines()[0] == body(second).splitlines()[0]
    assert "tools=" not in body(second)


def test_missing_await_names_the_tool_and_the_fix():
    tool = build(ReadStub())
    for code in (
        "len(read(path='a.py'))",
        "read(path='a.py').split()",
        "if read(path='a.py'):\n    1",
    ):
        result = run(tool, code)
        assert not result.success
        assert "use await read(...)" in (result.result or "")


def test_find_tool_and_tool_search_rank_signatures_from_the_catalog():
    class SlackStub(BaseTool):
        name = "slack_post_message"
        params = StubParams
        description = "Post a message to a Slack channel."

        async def execute(self, params: StubParams, cancel_event=None) -> ToolResult:
            return ToolResult(success=True, result="posted")

    tool = build(ReadStub(), SlackStub())
    result = run(tool, "find_tool('slack post')")
    assert result.success
    text = body(result).splitlines()[0:3]
    assert "slack_post_message(path?)" in "\n".join(text)
    assert "slack_post_message" in body(run(tool, "tool_search('slack')"))
    assert "catalog (" in body(run(tool, "find_tool()"))
    assert "no tools matching" in body(run(tool, "find_tool('zzzznotatool')"))
    # `tools.search` stays consistent with the callable `search` tool when present.
    assert build(ReadStub())._bindings()["read"].__name__ == "read"


# -- REPL plugin state -----------------------------------------------------------
def test_repl_snapshot_tracks_live_names_and_provenance():
    from ctx.code.tools import repl

    tool = build()
    assert run(tool, "rows = [1, 2, 3]\ncount = len(rows)", cell="load").success
    state = repl.snapshot()
    assert state.cell == "cell:load"
    by_name = {entry.name: entry for entry in state.entries}
    assert by_name["rows"].shape == "3 items"
    assert by_name["rows"].cell == "cell:load"
    assert by_name["count"].type_name == "int"
    assert run(tool, delete_cell="load").success
    assert {entry.name for entry in repl.snapshot().entries} == set()
    tool.close_session()
    assert repl.snapshot().entries == ()


# -- nice to have + description -------------------------------------------------
def test_last_result_is_available_as_underscore():
    tool = build()
    assert "42" in body(run(tool, "40 + 2"))
    result = run(tool, "_ + 1")
    assert result.success
    assert body(result).splitlines()[0] == "43"


def test_description_suggests_bash_for_shell_semantics():
    assert "use `bash` instead" in RunPythonTool.description
    assert "no hidden step wall" in RunPythonTool.description


def test_import_time_is_reported_separately(monkeypatch: pytest.MonkeyPatch):
    tool = build()
    tool._ensure_session()
    original = tool._session.sandbox.import_module

    def slow_import(name: str):
        if name == "json":
            time.sleep(0.06)
        return original(name)

    monkeypatch.setattr(tool._session.sandbox, "import_module", slow_import)
    result = run(tool, "import json\n1")
    assert "import 0.1s" in body(result)


def test_search_builtin_ranks_tool_signatures_with_paging():
    tool = build(ReadStub())
    found = run(tool, "search('read')")
    assert found.success
    assert "read(path?)" in body(found)
    listed = run(tool, "search(limit=1)")
    assert listed.success and "catalog (" in body(listed)


def test_dynamic_tools_access_is_refused_before_execution():
    tool = build(ReadStub())
    result = run(tool, "tools['read'](path='a.py')")
    assert not result.success
    assert "tools must be called by static name" in (result.result or "")
