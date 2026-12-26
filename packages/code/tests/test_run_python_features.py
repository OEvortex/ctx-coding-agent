"""The model-facing features of ``run_python``: introspection, tracebacks, cells, parity."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from ctx.agent.tools.base import BaseTool, ToolResult
from ctx.code.tools import packages as pkg_mod
from ctx.code.tools.repl.vm import parse_source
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
    assert "state:" in table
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
    assert f"/{DEFAULT_TIMEOUT_S:g}s" in body(default)
    chosen = run(tool, "1 + 1", timeout_s=120)
    assert "120s" in body(chosen)


def test_no_step_count_wall_under_the_chosen_clock():
    tool = build()
    result = run(tool, "total = 0\nfor i in range(100000):\n    total += i\ntotal", timeout_s=10)
    assert result.success
    assert body(result).splitlines()[0] == str(sum(range(100000)))


def test_timeout_names_the_callers_choice_and_the_line():
    tool = build()
    result = run(tool, "total = 0\nwhile True:\n    total += 1", timeout_s=0.2)
    assert not result.success
    text = body(result)
    assert "your chosen timeout of 0.2s was reached" in text
    assert "line 2" in text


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
        await asyncio.sleep(0.3)
        assert tool._session is not None
        tool._session.stop()
        return await asyncio.wait_for(task, timeout=10)

    result = asyncio.run(do_run())
    assert not result.success
    text = body(result)
    assert "KeyboardInterrupt: you stopped this run" in text
    assert "before stop" in text
    assert "state: " in text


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


# -- 10. codemode parity: options, store, discovery, output items -------------
def test_options_header_sets_the_clock_and_keeps_line_numbers():
    options, code = parse_source('# @options: {"timeout_s": 5}\nx = 1\nx')
    assert options == {"timeout_s": 5}
    assert code.splitlines()[0] == ""
    tool = build()
    result = run(tool, '# @options: {"timeout_s": 2}\n1 + 1')
    assert result.success
    assert "/2s" in body(result)
    bad = run(tool, '# @options: {"nope": 1}\n1')
    assert not bad.success
    assert "unknown option" in body(bad)


def test_store_and_load_survive_across_calls():
    tool = build()
    first = run(tool, "store('count', (load('count') or 0) + 1)\nload('count')")
    assert first.success
    assert body(first).splitlines()[0] == "1"
    second = run(tool, "store('count', (load('count') or 0) + 1)\nload('count')")
    assert second.success
    assert body(second).splitlines()[0] == "2"


def test_text_image_and_exit_are_output_items():
    tool = build()
    result = run(
        tool,
        "text('hello')\n"
        "image('data:image/png;base64,iVBORw0KGgo=')\n"
        "print('world')\n"
        "exit()\n"
        "'never'",
    )
    assert result.success
    assert "hello" in body(result)
    assert "world" in body(result)
    assert "never" not in body(result)
    assert result.images and result.images[0].mime_type == "image/png"


def test_discovery_globals_describe_the_available_tools():
    tool = build(ReadStub())
    result = run(tool, "api('read')\n")
    assert result.success
    assert "read(path?)" in body(result)
    tools = run(tool, "ALL_TOOLS")
    assert tools.success and "read" in body(tools)
    described = run(tool, "describeTool('read')")
    assert described.success and "ReadStub" not in body(described)
    searched = run(tool, "searchTools('read')")
    assert searched.success and "read(path?)" in body(searched)


def test_search_builtin_ranks_tool_signatures_with_paging():
    tool = build(ReadStub())
    found = run(tool, "search('read')")
    assert found.success
    assert "read(path?)" in body(found)
    listed = run(tool, "search(limit=1)")
    assert listed.success and "catalog (" in body(listed)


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


def test_missing_await_is_a_normal_python_error():
    tool = build(ReadStub())
    result = run(tool, "read(path='a.py').split()")
    assert not result.success
    assert "coroutine" in body(result)


def test_description_suggests_bash_for_shell_semantics():
    assert "use `bash` instead" in RunPythonTool.description
    assert "no hidden step wall" in RunPythonTool.description


# -- 11. packages install without a prompt now that the VM allows everything ----
def test_packages_install_directly_into_the_kernel_environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(pkg_mod, "plan_packages", lambda specs: _plan(specs))
    installed: list[int] = []
    monkeypatch.setattr(pkg_mod, "install_packages", lambda plan: installed.append(1))
    tool = build()
    result = run(tool, "import json\njson.dumps({'a': 1})", packages=["pyyaml"])
    assert result.success
    assert '{"a": 1}' in body(result)
    assert installed == [1]
    assert "pkgs: pyyaml" in body(result)


def test_invalid_package_spec_fails_closed():
    tool = build()
    result = run(tool, "1", packages=["requests; rm -rf /"])
    assert not result.success
    assert "invalid package spec" in (result.result or "")


def _plan(specs: list[str]):
    return pkg_mod.PackagePlan(
        specs=[pkg_mod.PackageSpec(raw=spec, name=spec) for spec in specs],
        changes=[],
        index="https://pypi.org/simple",
        display="",
    )


def test_session_save_and_restore_round_trips_the_namespace():
    tool = build()

    async def scenario() -> None:
        assert (await tool.execute(RunPythonParams(code="rows = [1, 2, 3]"))).success
        assert tool._session is not None
        state = await tool._session.save()
        assert state["items"]
        await tool._session.close()
        restored = await tool._session.restore(state)
        assert "rows" in restored["restored"]
        result = await tool.execute(RunPythonParams(code="sum(rows)"))
        assert result.success and body(result).splitlines()[0] == "6"

    asyncio.run(scenario())


def test_import_time_is_not_part_of_the_run_contract():
    tool = build()
    started = time.monotonic()
    result = run(tool, "import json\n1")
    assert result.success
    assert time.monotonic() - started < 10
