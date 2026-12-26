"""Tracebacks with real line numbers, caret, cell source cache and call histograms."""

from __future__ import annotations

import asyncio
from functools import wraps

import pytest
from ctx.code.tools.repl.sandbox import (
    Limits,
    Sandbox,
    SandboxLimitError,
    SandboxRuntimeError,
    Session,
)


def scenario(fn):
    @wraps(fn)
    def wrapper():
        asyncio.run(fn())

    return wrapper


@scenario
async def test_error_carries_frames_with_source_and_caret():
    session = Session(Sandbox())
    with pytest.raises(SandboxRuntimeError) as caught:
        await session.run("a = 1\nb = {}\nb['missing']")
    text = str(caught.value)
    assert 'File "<cell:c1>", line 3, in <module>' in text
    assert "b['missing']" in text
    assert "^" in text
    assert caught.value.frames[-1].line == 3


@scenario
async def test_frames_from_an_older_cell_keep_the_original_source():
    session = Session(Sandbox())
    await session.run("def parse(text):\n    return text.split(':')[1]", cell_name="make")
    with pytest.raises(SandboxRuntimeError) as caught:
        await session.run("payload = 'bad'\nparse(payload)")
    text = str(caught.value)
    assert "<cell:make>" in text
    assert "return text.split(':')[1]" in text
    assert "line 2, in parse" in text


@scenario
async def test_limit_error_has_the_loop_line_and_tool_histogram():
    tools = {"ping": lambda: None}
    session = Session(Sandbox(tools=tools, limits=Limits(max_tool_calls=3)))
    with pytest.raises(SandboxLimitError) as caught:
        await session.run("for i in range(5):\n    ping()")
    text = str(caught.value)
    assert "ping x 4" in text
    assert "line 2" in text


@scenario
async def test_session_namespace_is_not_pruned_by_default():
    session = Session(Sandbox())
    await session.run("rows = [0] * 50000")
    assert session.evicted == []
    assert await session.run("len(rows)") == 50000


@scenario
async def test_introspection_builtins_print_and_return_none():
    session = Session(Sandbox())
    assert await session.run("keep = 7\nstate()") is None
    assert "keep" in session.output
    assert "c1" in session.output
    assert await session.run("vars()") is None
    assert await session.run("dir()") is None
    assert await session.run("reset('keep')") is None
    assert session.names() == []


@scenario
async def test_named_cells_can_be_rerun_edited_and_deleted():
    session = Session(Sandbox())
    await session.run("rows = [1]\ncount = len(rows)", cell_name="load")
    assert session.provenance() == {"count": "cell:load", "rows": "cell:load"}
    assert await session.run_cell("load") is None
    assert await session.run("count") == 1
    assert await session.run_cell("load", "rows = [1, 2]\ncount = len(rows)\ncount") == 2
    assert session.delete_cell("load") == ["count", "rows"]
    assert session.names() == []
    with pytest.raises(SandboxRuntimeError):
        await session.run_cell("load")
