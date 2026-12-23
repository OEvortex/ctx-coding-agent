"""Built-in tools for the vx agent.

Each tool is a self-contained implementation owned by ``ctx.code``; the harness
infrastructure (``BaseTool``, ``ToolResult``, the registry) comes from
``ctx.agent``. Nothing here is imported until someone asks for the catalog:
``vx --help`` and a bare tool list should not pay for pydantic and aiofiles.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ctx.agent.tools.base import BaseTool

    ALL_TOOLS: tuple[BaseTool, ...]
    DEFAULT_TOOLS: list[str]

#: The catalog: module and the tool class it ships, in the order a request sees
#: it. One table, so the module list, the class list and ``DEFAULT_TOOLS``
#: cannot drift apart.
_TOOL_CLASSES: tuple[tuple[str, str], ...] = (
    (".read", "ReadTool"),
    (".apply_patch", "ApplyPatchTool"),
    (".bash", "BashTool"),
    (".run_python", "RunPythonTool"),
    (".web", "WebTool"),
    (".skill", "SkillTool"),
    (".ask_user", "AskUserTool"),
    (".todo", "TodoTool"),
    (".search", "SearchTool"),
    (".index", "IndexTool"),
    (".swarm", "SwarmTool"),
    (".swarm", "BoardTool"),
)

#: Tools only the top-level agent gets: the board belongs to a conversation's
#: swarm, not to a sub-agent.
PARENT_ONLY: frozenset[str] = frozenset({"swarm", "board"})

_CATALOG: dict[str, BaseTool] | None = None


def _catalog() -> dict[str, BaseTool]:
    """Build the tool instances once, on first use."""
    global _CATALOG
    if _CATALOG is None:
        catalog: dict[str, BaseTool] = {}
        for module, class_name in _TOOL_CLASSES:
            instance = getattr(importlib.import_module(module, __name__), class_name)()
            catalog[instance.name] = instance
        _CATALOG = catalog
    return _CATALOG


def get_tools(names: list[str] | None = None) -> list[BaseTool]:
    """Every built-in tool, or the named ones in catalog order."""
    tools = list(_catalog().values())
    if names is None:
        return tools
    wanted = set(names)
    return [tool for tool in tools if tool.name in wanted]


def register_all() -> list[BaseTool]:
    """Register the vx tools in the harness registry and return the instances."""
    from ctx.agent.tools import register_tools

    tools = list(_catalog().values())
    register_tools([t for t in tools if t.name not in PARENT_ONLY], is_default=True)
    register_tools([t for t in tools if t.name in PARENT_ONLY], is_default=True, parent_only=True)
    return tools


def __getattr__(name: str) -> Any:
    """``ALL_TOOLS`` and ``DEFAULT_TOOLS`` are the catalog, built on demand."""
    if name == "ALL_TOOLS":
        return tuple(_catalog().values())
    if name == "DEFAULT_TOOLS":
        return list(_catalog())
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["ALL_TOOLS", "DEFAULT_TOOLS", "PARENT_ONLY", "get_tools", "register_all"]
