"""Runtime construction must wire the code tool before a session exists.

``ConversationRuntime.__init__`` wires ``codemode`` from the tool pool, which
reads ``self.session`` to key the sandbox namespace. If that state is assigned
after the wiring call, constructing a runtime with the code tool raises
``'ConversationRuntime' object has no attribute 'session'`` and the TUI fails
to start.
"""

from __future__ import annotations

from typing import Any

from ctx.agent.runtime import ConversationRuntime
from ctx.agent.tools import register_tool, unregister_tool
from ctx.agent.tools.base import BaseTool
from ctx.protocol.types import ToolResult


class _FakeCodemode(BaseTool):
    name = "codemode"
    tool_source = None
    extensions = None
    permission = None
    session_key = "stale"

    def __init__(self) -> None:
        self.refreshed = False

    def refresh(self) -> None:
        self.refreshed = True

    async def execute(self, params: Any, cancel_event: Any = None) -> ToolResult:
        raise NotImplementedError


def test_runtime_wires_codemode_without_a_session(tmp_path):
    tool = _FakeCodemode()
    register_tool(tool)
    runtime = None
    try:
        runtime = ConversationRuntime(
            cwd=str(tmp_path),
            model="m",
            model_provider="p",
            tools=[tool],
            warm_model_catalog=False,
        )
        assert runtime.session is None
        assert tool.session_key is None
        assert tool.refreshed
        assert tool.tool_source() == [tool]
    finally:
        if runtime is not None:
            runtime._unwire_codemode()
        unregister_tool("codemode")
