"""The Code Mode-style tool layer: namespaces, catalog, hooks, scan and results."""

from __future__ import annotations

import asyncio

import pytest
from ctx.code.tools.repl.sandbox import Sandbox, SandboxSyntaxError, ToolHooks, ToolSpec
from ctx.code.tools.repl.sandbox.errors import SandboxRuntimeError
from ctx.code.tools.repl.sandbox.tools import scan_tools


async def _lookup(order_id: str) -> dict[str, str]:
    await asyncio.sleep(0)
    return {"id": order_id, "status": "open"}


def _run(coro):
    return asyncio.run(coro)


def test_nested_tools_are_callable_by_dotted_namespace():
    sandbox = Sandbox(
        tools={
            "orders": {
                "lookup": ToolSpec(
                    name="orders.lookup",
                    fn=_lookup,
                    description="Look up an order by id.",
                    signature="orders.lookup(id: str)",
                )
            }
        }
    )
    assert _run(sandbox.run("await tools.orders.lookup('o1')")) == {"id": "o1", "status": "open"}
    assert "orders.lookup(id: str)" in _run(sandbox.run("search('order')"))
    assert "catalog (1 tools)" in _run(sandbox.run("find_tool()"))
    entry = sandbox.registry.catalog()[0]
    assert entry.path == "orders.lookup"
    assert entry.description == "Look up an order by id."


def test_search_builtin_supports_paging_and_kwargs():
    tools = {f"t{n}": (lambda n=n: n) for n in range(4)}
    sandbox = Sandbox(tools=tools)
    page0 = _run(sandbox.run("search(limit=2)"))
    page1 = _run(sandbox.run("search(limit=2, page=1)"))
    assert "catalog (4 tools)" in page0
    assert "t0(" in page0 and "t2(" in page1
    assert "t0(" not in page1


def test_hooks_see_call_keys_and_outcomes():
    seen: list[tuple] = []

    def before(invocation):
        seen.append(("before", invocation.path, invocation.key, invocation.kwargs))

    def after(invocation, outcome):
        seen.append(("after", invocation.path, invocation.key, outcome.status, outcome.value))

    sandbox = Sandbox(
        tools={"ping": lambda who="world": f"pong {who}"},
        hooks=ToolHooks(before=before, after=after),
    )
    assert _run(sandbox.run("ping(who='you')", run_id="run-1")) == "pong you"
    assert seen == [
        ("before", "ping", "run-1:1", {"who": "you"}),
        ("after", "ping", "run-1:1", "success", "pong you"),
    ]
    assert sandbox.tool_call_log[0].key == "run-1:1"
    assert sandbox.tool_call_log[0].status == "success"


def test_a_failing_before_hook_denies_the_call():
    def deny(_invocation):
        raise PermissionError("approval required")

    sandbox = Sandbox(tools={"ping": lambda: "pong"}, hooks=ToolHooks(before=deny))
    result = _run(sandbox.execute("ping()"))
    assert not result.ok
    assert result.error is not None and result.error.kind == "ToolFailure"
    assert "approval required" in result.error.message
    assert result.tool_calls[0].status == "denied"
    # The gate is a guest exception too, so a program can catch it.
    caught = _run(sandbox.run("try:\n    ping()\nexcept PermissionError as e:\n    str(e)"))
    assert "approval required" in caught


def test_call_ids_increment_and_after_hook_sees_failures():
    outcomes: list[str] = []

    def fail():
        raise ValueError("boom")

    sandbox = Sandbox(
        tools={"fail": fail},
        hooks=ToolHooks(after=lambda inv, outcome: outcomes.append(f"{inv.key}:{outcome.status}")),
    )
    with pytest.raises(SandboxRuntimeError):
        _run(sandbox.run("fail()", run_id="r"))
    assert outcomes == ["r:1:failure"]
    assert sandbox.tool_call_log[0].error == "boom"


def test_tool_call_limit_is_reported_as_a_diagnostic():
    sandbox = Sandbox(tools={"ping": lambda: None}, limits=Sandbox().limits)
    sandbox.limits.max_tool_calls = 1
    result = _run(sandbox.execute("ping()\nping()"))
    assert not result.ok
    assert result.error is not None and result.error.kind == "ToolCallLimitExceeded"
    assert len(result.tool_calls) == 2


def test_structured_execute_reports_values_logs_and_diagnostics():
    sandbox = Sandbox()

    async def check():
        ok = await sandbox.execute("print('hi')\n1 + 2")
        assert ok.ok and ok.value == 3
        assert ok.logs == "hi\n"
        bad = await sandbox.execute("raise ValueError('bad')")
        assert not bad.ok
        assert bad.error is not None and bad.error.kind == "ExecutionFailure"
        assert "ValueError: bad" in bad.error.message
        syntax = await sandbox.execute("def f(a, /):\n    return a")
        assert not syntax.ok
        assert syntax.error is not None and syntax.error.kind == "UnsupportedSyntax"
        timed = Sandbox(limits=Sandbox().limits)
        timed.limits.max_steps = 10
        limited = await timed.execute("while True:\n    pass")
        assert not limited.ok
        assert limited.error is not None
        assert isinstance(limited.error.kind, str)

    _run(check())


def test_scan_tools_finds_static_paths_in_order():
    code = "a = await tools.orders.lookup('o1')\nawait tools.notes.add(a)\n"
    assert scan_tools(code) == ["orders.lookup", "notes.add"]
    assert scan_tools("1 + 1") == []


@pytest.mark.parametrize(
    "code", ["tools['read']()", "tools[name]()", "alias = tools\n", "call(tools)", "tools = {}"]
)
def test_scan_tools_refuses_dynamic_or_aliased_use(code):
    with pytest.raises(SandboxSyntaxError):
        scan_tools(code)


def test_scan_tools_reports_syntax_errors():
    with pytest.raises(SandboxSyntaxError):
        scan_tools("def broken(:\n")
