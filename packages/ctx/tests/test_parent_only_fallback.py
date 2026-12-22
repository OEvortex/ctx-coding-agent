"""The tool-name fallback respects ``parent_only``.

A sub-agent's tool list has no ``swarm`` or ``board``. The registry still does,
so a model that names one has to be answered "unknown tool" rather than be
handed the coordinator's own tool.
"""

from __future__ import annotations

from typing import Any

import pytest
from ctx.agent.tools import BaseTool, get_parent_only_tools, register_tool, unregister_tool
from ctx.agent.turn import _finalize_tool_call_data
from ctx.protocol.types import ToolResult
from pydantic import BaseModel

NAME = "parent_only_probe"


class _ProbeParams(BaseModel):
    pass


class _Probe(BaseTool[_ProbeParams]):
    name = NAME
    params = _ProbeParams
    description = "A parent-only probe."

    async def execute(self, params: Any, cancel_event: Any | None = None) -> ToolResult:
        return ToolResult(success=True, result="ran")


def _resolve(tools: list[BaseTool]):
    return _finalize_tool_call_data(
        {"id": "call_1", "name": NAME, "arguments": "{}", "ended": True, "final_arguments": {}},
        tools,
    )


@pytest.fixture
def probe():
    tool = _Probe()
    register_tool(tool, is_default=True, parent_only=True)
    yield tool
    unregister_tool(NAME)


def test_the_probe_really_is_parent_only(probe):
    assert NAME in get_parent_only_tools()


def test_a_sub_agent_cannot_reach_a_parent_only_tool(probe):
    # An empty pool is the sub-agent: it was given no parent-only tool, and the
    # registry fallback must not hand it one.
    assert _resolve([]).tool is None


def test_the_conversation_that_has_the_tool_still_uses_it(probe):
    resolved = _resolve([probe])
    assert resolved.tool is probe
    assert resolved.preflight_error is None


def test_an_unregistered_name_is_still_unknown(probe):
    assert (
        _finalize_tool_call_data(
            {"id": "c", "name": "no_such_tool", "arguments": "{}", "ended": True}, []
        ).tool
        is None
    )
