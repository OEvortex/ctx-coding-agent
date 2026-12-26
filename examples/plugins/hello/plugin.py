"""hello — the worked example plugin for the ctx plugin system.

It shows the whole shape a real plugin has:

* a validated ``config`` (pydantic) read from the row;
* a service published as ``ctx.hello`` for other plugins to ``require``;
* a tool and a slash command registered on the composition's services;
* an event listener, unwound automatically on unload;
* teardown registered with ``ctx.effect`` so disabling the plugin removes
  exactly what it added.
"""

from __future__ import annotations

from ctx.agent.tools.base import BaseTool
from ctx.plugins import plugin
from ctx.protocol.types import ToolResult
from pydantic import BaseModel


class Config(BaseModel):
    greeting: str = "Hello"
    punctuation: str = "!"


class GreetParams(BaseModel):
    name: str = "world"


class HelloService:
    """``ctx.hello`` — the plugin's own little API."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.pings: list[str] = []

    def greet(self, name: str = "world") -> str:
        return f"{self.config.greeting}, {name}{self.config.punctuation}"


class HelloTool(BaseTool[GreetParams]):
    name = "hello"
    description = "Say hello to someone."
    params = GreetParams
    mutating = False
    parallel_safe = True

    def __init__(self, service: HelloService) -> None:
        self.service = service

    async def execute(self, params: GreetParams, cancel_event=None) -> ToolResult:
        return ToolResult(success=True, result=self.service.greet(params.name))


@plugin(name="hello", inject=("tools", "commands"), config=Config)
def apply(ctx, config: Config) -> None:
    service = HelloService(config)
    ctx.provide("hello", service)

    ctx.tools.register(HelloTool(service))
    ctx.effect(lambda: ctx.tools.forget("hello"))

    ctx.commands.register(
        "hello", lambda *args: service.greet(args[0] if args else "world"), "say hello"
    )
    ctx.effect(lambda: ctx.commands.unregister("hello"))

    ctx.on("hello_ping", lambda name: service.pings.append(service.greet(name)))


PLUGIN = apply
