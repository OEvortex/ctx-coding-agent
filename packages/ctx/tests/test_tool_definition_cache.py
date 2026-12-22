"""Tool definitions are cached per params model, and byte-identical.

``get_tool_definitions`` runs once per streaming turn (``ctx.agent.turn``) and
used to pay ``model_json_schema()`` for every tool on every request — ~12 ms of
the ~14 ms request cost. A tool's schema is static per params model, so the
slimmed result is cached and a deep copy is handed out.

These tests pin both halves: the cache behaves (a caller mutating a definition
cannot poison it, a tool added between calls still appears, two params models
never share a schema), and the emitted definitions match the output recorded
under ``fixtures/`` before the cache landed.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Literal

import pytest
from ctx.agent.sdk.tools import tool
from ctx.agent.tools import BaseTool, clear_tool_schema_cache, define_tool, get_tool_definitions
from ctx.agent.tools.schema_tool import SchemaTool
from ctx.protocol.types import ConstrainedSampling, ToolResult
from pydantic import BaseModel, Field

FIXTURES = Path(__file__).parent / "fixtures"


class Window(BaseModel):
    start: int = Field(default=0, ge=0, le=1000, description="First row.")
    mode: Literal["rows", "cols"] = "rows"


class NestedParams(BaseModel):
    """A params model with a nested model and a nullable union."""

    path: str = Field(min_length=1, max_length=200, description="File to read.")
    window: Window
    value: int | str | None = None
    tags: list[str] = Field(default_factory=list, description="Filters.")


class NestedTool(BaseTool):
    name = "nested"
    params = NestedParams
    description = "Read through a window."

    async def execute(self, params: NestedParams, cancel_event: Any | None = None) -> ToolResult:
        return ToolResult(success=True, result=params.path)


class GrammarTool(BaseTool):
    name = "grammar"
    params = NestedParams
    description = "Same params, grammar-constrained."
    constrained_sampling = ConstrainedSampling(
        type="grammar", variants={"openai": 'root ::= "ok"'}
    )

    async def execute(self, params: NestedParams, cancel_event: Any | None = None) -> ToolResult:
        return ToolResult(success=True, result="ok")


class BareTool(BaseTool):
    """Neither a ``parameters`` dict nor a params model: an empty schema."""

    name = "bare"
    description = "Takes nothing discoverable."

    async def execute(self, params: Any, cancel_event: Any | None = None) -> ToolResult:
        return ToolResult(success=True, result="bare")


@tool
def lookup(city: str, days: int = 3, units: Literal["c", "f"] = "c") -> str:
    """Look up a forecast.

    :param city: City name.
    :param days: How many days ahead.
    :param units: Temperature units.
    """
    return f"{city} {days} {units}"


def schema_tool(name: str = "raw_schema") -> SchemaTool:
    return define_tool(
        name,
        "A tool defined by an explicit JSON schema.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to search for."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "kind": {"type": "string", "enum": ["fast", "deep"]},
            },
            "required": ["query"],
        },
        execute=lambda args, ctx: "ok",
    )


def ctx_toolset() -> list[BaseTool]:
    """The ctx-level surface: both schema paths plus the empty-schema branch."""
    return [NestedTool(), GrammarTool(), lookup, schema_tool(), BareTool()]


def code_toolset() -> list[BaseTool]:
    """The real shipped toolset (``packages/code``), when it is importable."""
    pytest.importorskip("ctx.code.tools")
    from ctx.code.tools import get_tools

    return get_tools()


def as_dicts(tools: list[BaseTool]) -> list[dict[str, Any]]:
    return [d.model_dump(mode="json") for d in get_tool_definitions(tools)]


def fixture(name: str) -> list[dict[str, Any]]:
    return json.loads((FIXTURES / name).read_text())


@pytest.mark.parametrize(
    ("tools", "name"),
    [(ctx_toolset, "tool_definitions.json"), (code_toolset, "tool_definitions_code.json")],
    ids=["ctx", "code"],
)
def test_definitions_match_pre_cache_fixture(tools, name) -> None:
    assert as_dicts(tools()) == fixture(name)


def test_consecutive_calls_are_equal() -> None:
    clear_tool_schema_cache()
    first = get_tool_definitions(ctx_toolset())
    second = get_tool_definitions(ctx_toolset())
    assert first == second
    assert [d.name for d in first] == [t.name for t in ctx_toolset()]


def test_warm_call_does_not_regenerate_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    original = BaseModel.model_json_schema.__func__

    def counting(cls: type[BaseModel], *args: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append(cls.__name__)
        return original(cls, *args, **kwargs)

    monkeypatch.setattr(NestedParams, "model_json_schema", classmethod(counting))
    clear_tool_schema_cache()

    get_tool_definitions([NestedTool()])
    assert calls == ["NestedParams"]
    get_tool_definitions([NestedTool()])
    assert calls == ["NestedParams"]


def test_caller_mutation_does_not_poison_the_cache() -> None:
    clear_tool_schema_cache()
    first = get_tool_definitions([NestedTool()])
    first[0].parameters["properties"]["path"]["description"] = "tampered"
    first[0].parameters["properties"]["window"]["title"] = "tampered"
    first[0].description = "tampered"
    first.append(first[0])

    second = get_tool_definitions([NestedTool()])
    assert len(second) == 1
    assert second[0].description == "Read through a window."
    assert second[0].parameters["properties"]["path"]["description"] == "File to read."
    assert "title" not in second[0].parameters["properties"]["window"]


def test_tool_added_between_calls_appears() -> None:
    clear_tool_schema_cache()
    assert [d.name for d in get_tool_definitions([NestedTool()])] == ["nested"]
    assert [d.name for d in get_tool_definitions([NestedTool(), schema_tool()])] == [
        "nested",
        "raw_schema",
    ]


def test_cache_key_distinguishes_params_models() -> None:
    class OtherParams(BaseModel):
        path: str = Field(description="Something else entirely.")

    class OtherTool(BaseTool):
        name = "nested"
        params = OtherParams
        description = "Same name, different params."

        async def execute(
            self, params: OtherParams, cancel_event: Any | None = None
        ) -> ToolResult:
            return ToolResult(success=True, result="")

    clear_tool_schema_cache()
    assert (
        get_tool_definitions([NestedTool()])[0].parameters["properties"]
        != (get_tool_definitions([OtherTool()])[0].parameters["properties"])
    )


def test_returned_definitions_are_independent_copies() -> None:
    clear_tool_schema_cache()
    first = get_tool_definitions([NestedTool()])
    first[0].parameters["properties"]["tags"]["items"]["type"] = "integer"
    assert get_tool_definitions([NestedTool()])[0].parameters["properties"]["tags"]["items"] == {
        "type": "string"
    }
    assert copy.deepcopy(first) != get_tool_definitions([NestedTool()])
