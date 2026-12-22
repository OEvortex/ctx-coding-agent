"""The params model a tool hands the model: nullable, and always an object.

Two shapes that used to reach the provider malformed: a ``@tool`` function that
spells an optional parameter ``x: str = None``, and a ``SchemaTool`` whose JSON
schema carries no ``type``. Both are recoverable here rather than as a request
the model cannot answer.
"""

from __future__ import annotations

from ctx.agent.sdk.tools import tool
from ctx.agent.tools import get_tool_definitions
from ctx.agent.tools.schema_tool import SchemaTool


@tool
def shout(text: str, suffix: str = None) -> str:  # noqa: RUF013  # ty: ignore[invalid-parameter-default]
    """Repeat text, optionally with a suffix."""
    return text + (suffix or "")


def test_an_optional_parameter_accepts_an_explicit_null():
    # `str = None` is the common spelling of an optional parameter. Sent as a
    # non-nullable `str` it rejects the `null` models routinely send for an
    # unset optional, and the rejection is invisible in the schema.
    params = shout.params(text="hi", suffix=None)
    assert params.suffix is None


def test_an_optional_parameter_is_still_required_to_be_a_string():
    assert shout.params(text="hi", suffix="!").suffix == "!"
    assert "suffix" not in shout.params.model_json_schema()["required"]


def test_a_schema_tool_without_a_type_still_ships_an_object_schema():
    tool = SchemaTool(
        name="loose",
        description="A schema with no type of its own.",
        parameters={"properties": {"q": {"type": "string"}}},
        execute=lambda args, ctx: "ok",
    )
    [definition] = get_tool_definitions([tool])
    assert definition.parameters["type"] == "object"
    assert definition.parameters["properties"]["q"]["type"] == "string"
    assert definition.parameters["required"] == []


def test_an_enum_reaches_the_provider_and_other_bounds_are_validated_only():
    # ``_slim_schema`` drops length/bound keywords before a request, so a
    # plugin's ``maxItems`` shapes validation but never the model's view. Only
    # ``enum`` survives to the provider; a docstring that promises otherwise
    # sends readers looking for enforcement that is not there.
    tool = SchemaTool(
        name="bounded",
        description="A list with bounds and a closed set.",
        parameters={
            "type": "object",
            "properties": {
                "items": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
                "kind": {"type": "string", "enum": ["fast", "deep"]},
            },
        },
        execute=lambda args, ctx: "ok",
    )
    [definition] = get_tool_definitions([tool])
    assert definition.parameters["properties"]["items"].get("maxItems") is None
    assert definition.parameters["properties"]["kind"]["enum"] == ["fast", "deep"]
