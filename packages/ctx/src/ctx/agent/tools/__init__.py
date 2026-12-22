"""Harness-level tool infrastructure: contract, schema shaping, and registry.

Provides the :class:`BaseTool` contract, schema shaping for LLM tool
definitions, and the dynamic tool registry. The harness ships **no tools** —
every concrete tool is implemented by a product package and mounted through
the plugin composition; see :mod:`ctx.plugins`.
"""

from __future__ import annotations

import copy
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ctx.protocol.types import ToolDefinition

from .base import BaseTool
from .schema_tool import SchemaTool, define_tool

#: Well-known names of the session-wired tools. The tools themselves ship in
#: the product package, but the names are harness-level: the runtime resolves
#: them from the registry without importing a product package.
CODEMODE_TOOL_NAME = "codemode"
TOOL_SEARCH_TOOL_NAME = "tool_search"

__all__ = [
    "CODEMODE_TOOL_NAME",
    "TOOL_SEARCH_TOOL_NAME",
    "BaseTool",
    "SchemaTool",
    "ToolFlair",
    "clear_tool_schema_cache",
    "define_tool",
    "get_all_tools",
    "get_default_tools",
    "get_parent_only_tools",
    "get_tool",
    "get_tool_definitions",
    "get_tools_with_extras",
    "lookup_default_tool",
    "register_tool",
    "register_tool_flair",
    "register_tools",
    "set_default_tool_lookup",
    "tool_flair",
    "unregister_tool",
    "unregister_tool_flair",
]

_TOOL_REGISTRY: dict[str, BaseTool] = {}
_DEFAULT_TOOL_NAMES: list[str] = []
_PARENT_ONLY_TOOL_NAMES: set[str] = set()
_default_tool_lookup: Any = None


@dataclass(frozen=True)
class ToolFlair:
    """Presentation metadata a product attaches to a tool name.

    The harness owns the *mechanism* (status-line pickers, activity labels,
    tool-breakdown nouns); the product owns the *content*. Registering flair
    is optional — an unregistered tool renders with generic fallbacks.
    """

    status_lines: tuple[str, ...] = ()
    error_lines: tuple[str, ...] = ()
    activity: str = ""
    nouns: tuple[str, str] = ("", "")


_TOOL_FLAIR: dict[str, ToolFlair] = {}


def register_tool_flair(
    name: str,
    *,
    status_lines: tuple[str, ...] = (),
    error_lines: tuple[str, ...] = (),
    activity: str = "",
    nouns: tuple[str, str] = ("", ""),
) -> None:
    """Attach presentation flair to a tool name (idempotent, last wins)."""
    _TOOL_FLAIR[name.lower()] = ToolFlair(
        status_lines=tuple(status_lines),
        error_lines=tuple(error_lines),
        activity=activity,
        nouns=tuple(nouns),
    )


def unregister_tool_flair(name: str) -> None:
    _TOOL_FLAIR.pop(name.lower(), None)


def tool_flair(name: str) -> ToolFlair | None:
    """Look up registered flair for ``name`` (case-insensitive)."""
    return _TOOL_FLAIR.get(name.lower())


def register_tool(
    tool: BaseTool | type[BaseTool],
    *,
    is_default: bool = False,
    parent_only: bool = False,
    override: bool = True,
) -> BaseTool:
    """Register a tool instance or class in the global harness tool registry."""
    instance = tool() if isinstance(tool, type) else tool
    name = instance.name
    if not override and name in _TOOL_REGISTRY:
        return _TOOL_REGISTRY[name]
    _TOOL_REGISTRY[name] = instance
    if is_default and name not in _DEFAULT_TOOL_NAMES:
        _DEFAULT_TOOL_NAMES.append(name)
    if parent_only:
        _PARENT_ONLY_TOOL_NAMES.add(name)
    return instance


def register_tools(
    tools: Sequence[BaseTool | type[BaseTool]],
    *,
    is_default: bool = False,
    parent_only: bool = False,
    override: bool = True,
) -> list[BaseTool]:
    """Register multiple tools in the global harness tool registry."""
    return [
        register_tool(t, is_default=is_default, parent_only=parent_only, override=override)
        for t in tools
    ]


def unregister_tool(name: str) -> None:
    """Remove a tool from the global registry."""
    _TOOL_REGISTRY.pop(name, None)
    if name in _DEFAULT_TOOL_NAMES:
        _DEFAULT_TOOL_NAMES.remove(name)
    _PARENT_ONLY_TOOL_NAMES.discard(name)


def get_tool(name: str) -> BaseTool | None:
    """Look up a registered tool by name, with fallback to legacy lookup."""
    tool = _TOOL_REGISTRY.get(name)
    if tool is not None:
        return tool
    if _default_tool_lookup is not None:
        return _default_tool_lookup(name)
    return None


# Alias for backwards compatibility
lookup_default_tool = get_tool


def get_all_tools() -> dict[str, BaseTool]:
    """Return a copy of all currently registered tools (name -> tool)."""
    return dict(_TOOL_REGISTRY)


def get_default_tools() -> list[str]:
    """Return the tool names that are default for the current mode."""
    return list(_DEFAULT_TOOL_NAMES)


def get_parent_only_tools() -> set[str]:
    """Return a set of tool names restricted to top-level / parent agents."""
    return set(_PARENT_ONLY_TOOL_NAMES)


def get_tools_with_extras(
    base_tools: list[str] | None = None, extra_tools: list[BaseTool] | None = None
) -> list[BaseTool]:
    """Assemble the active tool list from base tool names + extra tools.

    An extra may ship a tool whose name matches a built-in to replace it;
    deduping on identity would silently keep the built-in. Replace in place so
    ordering holds.
    """
    tools: list[BaseTool] = []
    target_names = base_tools if base_tools is not None else get_default_tools()
    for name in target_names:
        tool = get_tool(name)
        if tool is not None and tool not in tools:
            tools.append(tool)
    if extra_tools:
        ext_names = {t.name for t in extra_tools}
        tools = [t for t in tools if t.name not in ext_names]
        for ext_tool in extra_tools:
            if not any(t.name == ext_tool.name for t in tools):
                tools.append(ext_tool)
    return tools


def set_default_tool_lookup(lookup: Any) -> None:
    """Register a fallback ``name -> BaseTool | None`` resolver."""
    global _default_tool_lookup
    _default_tool_lookup = lookup


_SCHEMA_DROP_KEYS = frozenset(
    {"title", "minLength", "maxLength", "minItems", "maxItems", "default", "$schema"}
)


def _inline_refs(node: Any, defs: dict[str, Any], seen: frozenset[str] = frozenset()) -> Any:
    """Replace ``$ref`` pointers with the definition they point at.

    Providers differ wildly in whether they resolve JSON-Schema references. A
    nested pydantic model (e.g. ``apply_patch``'s ``ops -> PatchOp -> PatchEdit``)
    is emitted as ``$defs`` + ``$ref``, which many models silently ignore — so
    the tool looks like it takes no useful arguments and never gets called. Send
    a self-contained schema instead.
    """
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/") and ref.rsplit("/", 1)[-1] in defs:
            name = ref.rsplit("/", 1)[-1]
            if name not in seen:
                target = _inline_refs(defs[name], defs, seen | {name})
                siblings = {
                    k: _inline_refs(v, defs, seen)
                    for k, v in node.items()
                    if k not in ("$ref", "$defs")
                }
                if isinstance(target, dict):
                    return {**target, **siblings}
                return target
            # A self-referential model (a tree node whose child is a tree node)
            # cannot be inlined. Say "object" rather than leave a `$ref` behind
            # with no `$defs` to resolve it: an unresolvable pointer is a 400 on
            # the whole request, while a plain object still lets the model call
            # the tool.
            return {"type": "object"}
        return {k: _inline_refs(v, defs, seen) for k, v in node.items() if k != "$defs"}
    if isinstance(node, list):
        return [_inline_refs(item, defs, seen) for item in node]
    return node


def _slim_schema(node: Any) -> Any:
    """Shrink pydantic JSON schema for the LLM."""
    defs = node.get("$defs") if isinstance(node, dict) else None
    if isinstance(defs, dict):
        node = _inline_refs(node, defs)
    if isinstance(node, dict):
        any_of = node.get("anyOf")
        if isinstance(any_of, list):
            non_null = [s for s in any_of if s.get("type") != "null"]
            if len(non_null) == 1:
                merged = {k: v for k, v in node.items() if k != "anyOf"}
                merged.update(non_null[0])
                node = merged
        return {k: _slim_schema(v) for k, v in node.items() if k not in _SCHEMA_DROP_KEYS}
    if isinstance(node, list):
        return [_slim_schema(item) for item in node]
    return node


def build_tool_description(tool: BaseTool) -> str:
    """The description to send for ``tool``.

    A tool may compute its own, because some are a function of state the static
    attribute cannot express: ``codemode`` lists the tools a script can call,
    and that set changes on reload. A description naming tools that no longer
    exist is worse than no catalog at all.
    """
    builder = getattr(tool, "build_description", None)
    return builder() if callable(builder) else tool.description


#: Slimmed JSON schema per params model class. ``model_json_schema()`` is the
#: single most expensive thing on the per-request path (12 of 14 ms for the
#: shipped toolset) and its output is a pure function of the model class, so
#: each class is generated once per process.
_SCHEMA_CACHE: dict[type, dict[str, Any]] = {}


def clear_tool_schema_cache() -> None:
    """Drop the cached tool schemas.

    A params model is immutable in practice, so entries do not go stale on
    their own; a test that redefines or monkeypatches one calls this to force
    regeneration. The cache holds a strong reference to each model class, so
    clearing it also releases classes a test defined locally.
    """
    _SCHEMA_CACHE.clear()


def _tool_parameters(tool: BaseTool) -> dict[str, Any]:
    """The slimmed parameter schema for ``tool``.

    Cached results are deep-copied out, so a caller that edits the definition
    it receives (pydantic's ``dict`` field only copies the top level) cannot
    poison what the next request sends.
    """
    if hasattr(tool, "parameters"):
        # ``SchemaTool`` carries its own JSON schema per instance and calls no
        # model method, so there is nothing expensive to cache here — and the
        # dict is the caller's, so keying a cache on it would be unsafe.
        return _slim_schema(tool.parameters)
    params = getattr(tool, "params", None)
    if params is None or not hasattr(params, "model_json_schema"):
        return {}
    cached = _SCHEMA_CACHE.get(params)
    if cached is None:
        cached = _slim_schema(params.model_json_schema())
        _SCHEMA_CACHE[params] = cached
    return copy.deepcopy(cached)


def get_tool_definitions(tools: list[BaseTool]) -> list[ToolDefinition]:
    """Extract tool definitions with slimmed JSON schemas for LLM API calls."""
    defs: list[ToolDefinition] = []
    for tool in tools:
        defs.append(
            ToolDefinition(
                name=tool.name,
                description=build_tool_description(tool),
                parameters=_tool_parameters(tool),
                # A tool opts in by declaring ``constrained_sampling``; the
                # provider decides whether it has a dialect for it.
                constrained_sampling=getattr(tool, "constrained_sampling", None),
            )
        )
    return defs
