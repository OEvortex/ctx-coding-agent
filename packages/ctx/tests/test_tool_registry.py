"""The tool registry's own rules: valid names, and a stable order.

Provider tool names are ``[A-Za-z0-9_-]{1,64}``; one name outside that fails
every request in the session, not just that tool's call. Order matters too: an
override must land where the built-in sat, or the model's view of the toolset
(and the prompt cache keyed on it) shifts for no reason.
"""

from __future__ import annotations

from typing import Any

import pytest
from ctx.agent.tools import (
    BaseTool,
    get_tool,
    get_tools_with_extras,
    register_tool,
    unregister_tool,
)
from ctx.protocol.types import ToolResult
from pydantic import BaseModel


class _Params(BaseModel):
    pass


def _tool(name: str) -> BaseTool:
    class _Probe(BaseTool[_Params]):
        params = _Params
        description = "a probe"

        async def execute(self, params: Any, cancel_event: Any = None) -> ToolResult:
            return ToolResult(success=True, result="ok")

    instance = _Probe()
    instance.name = name
    return instance


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    for name in ("server:read", "server_read", "first", "second", "override_me"):
        unregister_tool(name)


def test_an_unroutable_name_is_normalized_at_registration():
    tool = _tool("server:read")
    register_tool(tool)
    assert tool.name == "server_read"
    assert get_tool("server_read") is tool


def test_a_name_over_the_provider_limit_is_truncated():
    tool = _tool("t" * 80)
    register_tool(tool)
    try:
        assert len(tool.name) == 64
        assert get_tool(tool.name) is tool
    finally:
        unregister_tool(tool.name)


def test_a_valid_name_is_left_alone():
    tool = _tool("read")
    register_tool(tool)
    assert tool.name == "read"


def test_an_override_keeps_the_builtins_position():
    register_tool(_tool("first"), is_default=True)
    register_tool(_tool("second"))
    replacement = _tool("second")
    ordered = get_tools_with_extras(["first", "second"], [replacement])
    assert [tool.name for tool in ordered] == ["first", "second"]
    assert ordered[1] is replacement


def test_an_extra_with_a_new_name_is_appended():
    register_tool(_tool("first"), is_default=True)
    extra: Any = _tool("override_me")
    ordered = get_tools_with_extras(["first"], [extra])
    assert [tool.name for tool in ordered] == ["first", "override_me"]
