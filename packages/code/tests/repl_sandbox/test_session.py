"""A persistent namespace across runs: one interpreter, one env, many cells."""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable, Coroutine
from typing import Any

import pytest
from ctx.code.tools.repl.sandbox import (
    Limits,
    Sandbox,
    SandboxLimitError,
    SandboxRuntimeError,
    SandboxSyntaxError,
)
from ctx.code.tools.repl.sandbox.session import Cell, Session


def scenario(fn: Callable[[], Coroutine[Any, Any, None]]) -> Callable[[], None]:
    """Run an async test body through ``asyncio.run`` so pytest collects a plain function."""

    @functools.wraps(fn)
    def wrapper() -> None:
        asyncio.run(fn())

    return wrapper


async def search(query: str) -> list[str]:
    await asyncio.sleep(0)
    return [query, query + "-2"]


# -- 1. the namespace is shared between runs ------------------------------
@scenario
async def test_two_runs_share_the_namespace() -> None:
    session = Session(Sandbox())
    assert await session.run("x = 41") is None
    assert await session.run("x + 1") == 42


@scenario
async def test_classes_and_functions_survive() -> None:
    session = Session(Sandbox())
    await session.run(
        "class Point:\n    def __init__(self, x):\n        self.x = x\ndef double(n):\n    return n * 2"
    )
    assert await session.run("double(21)") == 42
    assert await session.run("Point(3).x") == 3
    assert {"Point", "double"} <= set(session.names())


# -- 2. sessions are isolated --------------------------------------------
@scenario
async def test_two_sessions_are_isolated() -> None:
    sandbox = Sandbox()
    first, second = Session(sandbox), Session(sandbox)
    await first.run("x = 1")
    assert second.names() == []
    with pytest.raises(SandboxRuntimeError) as caught:
        await second.run("x")
    assert caught.value.exc_type == "NameError"


# -- 3. per-run transient state resets ------------------------------------
@scenario
async def test_steps_reset_each_run() -> None:
    session = Session(Sandbox())
    await session.run("total = 0\nfor i in range(3000):\n    total += i")
    heavy = session.steps
    await session.run("1 + 1")
    assert heavy > 1000
    assert session.steps < 50


@scenario
async def test_tool_budget_is_per_run() -> None:
    session = Session(Sandbox(tools={"ping": lambda: None}, limits=Limits(max_tool_calls=3)))
    await session.run("for i in range(3):\n    ping()")
    await session.run("for i in range(3):\n    ping()")
    with pytest.raises(SandboxLimitError):
        await session.run("for i in range(3):\n    ping()\nping()")


@scenario
async def test_deadline_is_per_run() -> None:
    session = Session(Sandbox(limits=Limits(seconds=0.5)))
    await session.run("import time\nawait time.sleep(0.3)")
    await session.run("await time.sleep(0.3)")
    assert session.last_error == ""


@scenario
async def test_output_resets_each_run() -> None:
    session = Session(Sandbox())
    await session.run("print('first')")
    assert session.output == "first\n"
    await session.run("2")
    assert session.output == ""


@scenario
async def test_last_value_is_per_run() -> None:
    session = Session(Sandbox())
    await session.run("7")
    assert await session.run("x = 1") is None


# -- 4. imported modules persist ------------------------------------------
@scenario
async def test_module_alias_persists() -> None:
    session = Session(Sandbox())
    await session.run("import json")
    assert await session.run("json.dumps({'a': 1})") == '{"a": 1}'
    assert session.modules() == ["json"]
    assert "json" in session.names()


@scenario
async def test_from_import_and_alias_persist() -> None:
    session = Session(Sandbox())
    await session.run("import json as js\nfrom math import sqrt")
    assert await session.run("js.loads('[1]')") == [1]
    assert await session.run("sqrt(9)") == 3.0
    assert session.modules() == ["js"]


# -- 5. a function from run 1 is callable in run 2 ------------------------
@scenario
async def test_function_may_await_a_host_tool_in_a_later_run() -> None:
    session = Session(Sandbox(tools={"search": search}))
    await session.run("async def fetch(q):\n    return await search(q)")
    assert await session.run("await fetch('q')") == ["q", "q-2"]


@scenario
async def test_function_keeps_its_closure_and_defaults() -> None:
    session = Session(Sandbox())
    await session.run(
        "def make(n):\n    def add(m=1):\n        return n + m\n    return add\nadd1 = make(10)"
    )
    assert await session.run("add1()") == 11
    assert await session.run("add1(5)") == 15


# -- 6. failures mirror Sandbox.run and keep the namespace usable --------
@scenario
async def test_runtime_error_is_raised_and_recorded() -> None:
    session = Session(Sandbox())
    with pytest.raises(SandboxRuntimeError) as caught:
        await session.run("raise ValueError('bad key')")
    assert caught.value.exc_type == "ValueError"
    assert caught.value.message == "bad key"
    assert session.last_error == "ValueError: bad key"
    cell = session.cells()[-1]
    assert (cell.status, cell.error) == ("error", "ValueError: bad key")


@scenario
async def test_syntax_error_is_raised_and_recorded() -> None:
    session = Session(Sandbox())
    with pytest.raises(SandboxSyntaxError):
        await session.run("def f(:")
    assert session.cells()[-1].status == "error"
    assert session.last_error.startswith("SyntaxError: ")
    assert await session.run("1 + 1") == 2


@scenario
async def test_limit_error_is_raised_and_recorded() -> None:
    session = Session(Sandbox(limits=Limits(max_steps=5_000)))
    with pytest.raises(SandboxLimitError):
        await session.run("while True:\n    pass")
    assert session.cells()[-1].status == "error"
    assert "budget exhausted" in session.last_error


@scenario
async def test_failure_leaves_the_namespace_untouched() -> None:
    session = Session(Sandbox())
    await session.run("x = 1")
    with pytest.raises(SandboxRuntimeError):
        await session.run("x = 2\nmade = 3\nmissing")
    assert session.names() == ["x"]
    assert await session.run("x") == 1
    error_cell = session.cells()[-2]
    assert (error_cell.added, error_cell.changed) == ([], [])


# -- 7. the namespace budget evicts instead of raising -------------------
@scenario
async def test_namespace_budget_evicts_the_largest_value() -> None:
    session = Session(Sandbox(), max_namespace_bytes=50_000)
    await session.run("small = 1\nbig = 'x' * 200_000\nkeep = [1, 2]")
    assert session.evicted == ["big"]
    assert session.names() == ["keep", "small"]
    assert await session.run("small") == 1


@scenario
async def test_budget_never_evicts_modules_or_functions() -> None:
    session = Session(Sandbox(), max_namespace_bytes=1_000)
    await session.run("import json\ndef helper():\n    return 1\nblob = 'y' * 50_000")
    assert session.evicted == ["blob"]
    assert await session.run("json.dumps(helper())") == "1"


@scenario
async def test_budget_records_every_eviction_in_order() -> None:
    session = Session(Sandbox(), max_namespace_bytes=2_000)
    await session.run("a = 'z' * 5_000\nb = 'z' * 20_000\nc = 'z' * 10_000")
    assert session.evicted == ["b", "c", "a"]
    assert session.names() == []


# -- 8. cells are bounded ------------------------------------------------
@scenario
async def test_cells_keep_only_the_newest() -> None:
    session = Session(Sandbox(), max_cells=3)
    for index in range(5):
        await session.run(f"v = {index}")
    assert [cell.id for cell in session.cells()] == [3, 4, 5]
    assert session.cells()[-1].code == "v = 4"


@scenario
async def test_cells_record_names_and_preview() -> None:
    session = Session(Sandbox())
    await session.run("df = [1, 2, 3]\nrows = 3\ndf")
    cell = session.cells()[-1]
    assert isinstance(cell, Cell)
    assert cell.status == "ok"
    assert cell.added == ["df", "rows"]
    assert cell.changed == []
    assert cell.value_preview == "[1, 2, 3]"
    assert isinstance(cell.duration_ms, int)
    assert cell.duration_ms >= 0
    await session.run("df = [4, 5]")
    assert session.cells()[-1].changed == ["df"]


@scenario
async def test_value_preview_is_single_line_and_capped() -> None:
    session = Session(Sandbox())
    await session.run("'a' * 400")
    preview = session.cells()[-1].value_preview
    assert len(preview) <= 80
    assert "\n" not in preview
    assert preview.endswith("…")
    await session.run("x = 1")
    assert session.cells()[-1].value_preview == ""


# -- 9. output and steps describe the last run only ----------------------
@scenario
async def test_output_and_steps_reflect_the_last_run() -> None:
    session = Session(Sandbox())
    await session.run("print('a')\nprint('b')")
    assert session.output == "a\nb\n"
    await session.run("print('c')")
    assert session.output == "c\n"
    assert session.steps > 0


# -- 10. reset() returns the session to its builtins ---------------------
@scenario
async def test_reset_drops_every_user_name_and_stays_usable() -> None:
    session = Session(Sandbox())
    await session.run("a = 1\nb = 2")
    assert session.reset() == ["a", "b"]
    assert session.names() == []
    assert await session.run("len([1, 2])") == 2


@scenario
async def test_drop_removes_only_existing_user_names() -> None:
    session = Session(Sandbox())
    await session.run("a = 1\nimport json")
    assert sorted(session.drop("a", "nope", "len")) == ["a"]
    assert session.names() == ["json"]


# -- the inspection surface ----------------------------------------------
@scenario
async def test_names_and_namespace_are_copies() -> None:
    session = Session(Sandbox())
    await session.run("a = [1]\nb = 2")
    assert session.names() == ["a", "b"]
    view = session.namespace()
    assert view == {"a": [1], "b": 2}
    view["a"] = []
    assert session.namespace()["a"] == [1]
    cells = session.cells()
    cells.clear()
    assert len(session.cells()) == 1


@scenario
async def test_namespace_is_per_session_not_per_sandbox_tools() -> None:
    session = Session(Sandbox(tools={"ping": lambda: None}))
    assert session.names() == []
    assert await session.run("ping()") is None
    assert session.names() == []


# -- history() ------------------------------------------------------------
@scenario
async def test_history_renders_recent_cells_oldest_first() -> None:
    session = Session(Sandbox())
    await session.run("df = [1]\nrows = 2")
    await session.run("import json")
    with pytest.raises(SandboxRuntimeError):
        await session.run("missing")
    text = session.history(limit=2)
    assert text.splitlines() == [
        "c2 ok · 1 line · added json",
        "c3 error · NameError: name 'missing' is not defined",
    ]
    everything = session.history()
    assert everything.splitlines()[0].startswith("c1 ok · 2 lines · ")
    assert "added df, rows" in everything.splitlines()[0]


@scenario
async def test_history_is_empty_without_cells() -> None:
    session = Session(Sandbox())
    assert session.history() == ""
    await session.run("1")
    assert session.history(limit=0) == ""


@scenario
async def test_history_stays_under_the_cap() -> None:
    session = Session(Sandbox())
    for index in range(40):
        await session.run(f"name_{index} = '{index}' * 20")
    assert len(session.history(limit=40)) <= 2_000


# -- rebind(): the runtime may swap the tool set between runs -------------
@scenario
async def test_rebind_swaps_tools_without_touching_user_names() -> None:
    session = Session(Sandbox(tools={"greet": lambda: "hi"}))
    await session.run("keep = 1")
    assert await session.run("greet()") == "hi"
    assert session.rebind({"shout": lambda: "HI"}) == ["greet"]
    assert session.names() == ["keep"]
    with pytest.raises(SandboxRuntimeError):
        await session.run("greet()")
    assert await session.run("shout()") == "HI"


@scenario
async def test_rebind_keeps_a_user_name_that_shadows_a_tool() -> None:
    session = Session(Sandbox(tools={"greet": lambda: "hi"}))
    await session.run("def greet():\n    return 'mine'")
    session.rebind({"other": lambda: "there"})
    assert await session.run("greet()") == "mine"
    assert await session.run("other()") == "there"


@scenario
async def test_rebind_replaces_a_changed_binding() -> None:
    session = Session(Sandbox(tools={"n": lambda: 1}))
    assert await session.run("n()") == 1
    session.rebind({"n": lambda: 2})
    assert await session.run("n()") == 2


def test_a_spinning_program_can_be_stopped_from_the_host():
    """The interpreter breathes, so the loop can hand in a stop while a program runs."""

    async def body() -> None:
        session = Session(Sandbox(tools={}, limits=Limits(seconds=30)))
        ticks = 0

        async def heartbeat() -> None:
            nonlocal ticks
            while True:
                ticks += 1
                await asyncio.sleep(0.01)

        beat = asyncio.ensure_future(heartbeat())
        run = asyncio.ensure_future(
            session.run("total = 0\nfor i in range(100000000):\n    total += i")
        )
        await asyncio.sleep(0.05)
        session.stop()
        with pytest.raises(SandboxRuntimeError):
            await run
        beat.cancel()
        assert ticks > 0, "the event loop never got control while the program ran"
        # The namespace is as it was before the stopped run, not half-written.
        assert session.names() == []

    scenario(body)


def test_a_finished_run_clears_the_stop_flag():
    async def body() -> None:
        session = Session(Sandbox(tools={}, limits=Limits(seconds=5)))
        session.stop()
        assert await session.run("1 + 1") == 2

    scenario(body)
