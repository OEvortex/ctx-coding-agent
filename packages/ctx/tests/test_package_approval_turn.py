"""The turn engine's explicit allow/deny prompt for ``run_python`` packages."""

from __future__ import annotations

import pytest
from ctx.agent.turn import PendingToolCall, _TurnRunner
from ctx.ai.base import BaseProvider, ProviderConfig
from ctx.code.tools import packages as pkg_mod
from ctx.code.tools.run_python import RunPythonTool
from ctx.core.events import ToolApprovalEvent, ToolResultEvent
from ctx.core.permissions import ApprovalResponse
from ctx.protocol.types import TextContent, ToolCall


class _StubProvider(BaseProvider):
    name = "stub"

    def __init__(self) -> None:
        super().__init__(ProviderConfig(provider="stub", model="m", base_url="http://x"))

    async def _stream_impl(self, *args, **kwargs):
        return None

    def should_retry_for_error(self, error: Exception) -> bool:
        return False


def _runner(tool: RunPythonTool) -> _TurnRunner:
    return _TurnRunner(
        provider=_StubProvider(),
        messages=[],
        tools=[tool],
        system_prompt=None,
        turn=0,
        cancel_event=None,
        retry_delays=[0],
    )


def _pending(tool: RunPythonTool, **arguments) -> PendingToolCall:
    call = ToolCall(id="c1", name="run_python", arguments=arguments)
    return PendingToolCall(tool_call=call, tool=tool, display="python")


@pytest.mark.asyncio
async def test_denied_package_prompt_skips_execution(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        pkg_mod, "_dry_run", lambda specs, index: [f"download {specs[0]} 6.0 from {index}"]
    )
    tool = RunPythonTool()
    runner = _runner(tool)
    pending = _pending(tool, code="import unlikely_pkg\n1", packages=["unlikely-pkg"])

    events = []
    async for event in runner._run_one_tool_default(pending):
        if isinstance(event, ToolApprovalEvent):
            assert "download unlikely-pkg 6.0" in (event.display or "")
            assert "Jail:" in (event.display or "")
            assert event.future is not None
            event.future.set_result(ApprovalResponse.DENY)
        events.append(event)

    results = [e.result for e in events if isinstance(e, ToolResultEvent)]
    assert len(results) == 1
    assert results[0] is not None and results[0].is_error
    first = results[0].content[0]
    assert isinstance(first, TextContent)
    assert "package unlikely-pkg was denied" in (first.text or "")


@pytest.mark.asyncio
async def test_approved_package_sets_the_approval_context_for_execution(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        pkg_mod, "_dry_run", lambda specs, index: [f"download {specs[0]} 6.0 from {index}"]
    )
    monkeypatch.setattr(pkg_mod, "install_packages", lambda _plan: None)
    seen: list[bool | None] = []

    async def fake_bind(sandbox, plan):
        seen.append(pkg_mod.package_approval.get())
        return []

    monkeypatch.setattr(pkg_mod, "bind_packages", fake_bind)
    tool = RunPythonTool()
    runner = _runner(tool)
    pending = _pending(tool, code="1", packages=["pyyaml"])
    prompts = 0

    async for event in runner._run_one_tool_default(pending):
        if isinstance(event, ToolApprovalEvent):
            prompts += 1
            assert event.future is not None
            event.future.set_result(ApprovalResponse.APPROVE)

    assert prompts == 1
    assert seen == [True]
    assert pkg_mod.package_approval.get() is None
