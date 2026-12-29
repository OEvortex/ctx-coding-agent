"""Tests for the ``hello`` example plugin.

They use the same harness ``ctx plugin test`` uses, so a passing test means the
plugin mounts the way the app would mount it.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from ctx.plugins.builtins.commands import CommandService
from ctx.plugins.services import ToolService
from ctx.plugins.testkit import test_plugin

EXAMPLE = Path(__file__).resolve().parents[1]


def _load(**kwargs):
    tools = ToolService()
    commands = CommandService()
    result = test_plugin(EXAMPLE, services={"tools": tools, "commands": commands}, **kwargs)
    return result, tools, commands


def test_loads_and_provides_a_service():
    result, _tools, _commands = _load()
    try:
        assert result.failures == []
        assert result.plugin is not None
        assert result.ctx["hello"].greet() == "Hello, world!"
    finally:
        result.close()


def test_config_is_applied():
    result, _tools, _commands = _load(config={"greeting": "Hi", "punctuation": "!!"})
    try:
        assert result.ctx["hello"].greet("ctx") == "Hi, ctx!!"
    finally:
        result.close()


def test_registers_a_command_and_a_tool():
    result, tools, commands = _load()
    try:
        assert "hello" in commands
        assert commands.dispatch("hello", "there") == "Hello, there!"

        tool = tools.get("hello")
        assert tool is not None
        outcome = asyncio.run(tool.execute(tool.params(name="ctx")))
        assert outcome.success
        assert outcome.result == "Hello, ctx!"
    finally:
        result.close()


def test_listens_for_events():
    result, _tools, _commands = _load()
    try:
        asyncio.run(result.ctx.emit("hello_ping", "ping"))
        assert result.ctx["hello"].pings == ["Hello, ping!"]
    finally:
        result.close()


def test_unload_removes_what_it_registered():
    result, tools, commands = _load()
    assert "hello" in commands
    assert tools.get("hello") is not None
    result.close()
    assert "hello" not in commands
    assert tools.get("hello") is None
