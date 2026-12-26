"""Field-weighted tool discovery for scripts inside ``run_python``.

A model that knows only a few pinned tools can find the rest by calling
``find_tool('slack')`` (also ``tool_search('slack')``) inside a program. Scoring
weights the tool name and parameter names above the prose description, so common
verbs like ``list`` or ``get`` do not bury the right tool. Nothing here activates
or authorizes a tool: the script still calls it through the normal permission gate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ctx.agent.tools.base import BaseTool

_WORDS = re.compile(r"[A-Za-z0-9_]+")


@dataclass(frozen=True)
class CatalogEntry:
    name: str
    description: str
    params: tuple[str, ...]
    param_docs: str


def _schema_fields(tool: BaseTool) -> tuple[tuple[str, ...], str]:
    try:
        schema = tool.params.model_json_schema()
    except Exception:  # noqa: BLE001 - a broken schema must not break discovery
        return (), ""
    properties = schema.get("properties") or {}
    required = set(schema.get("required") or ())
    params = tuple(
        f"{name}?" if name not in required else name
        for name in properties
        if isinstance(name, str)
    )
    docs = " ".join(
        str(spec.get("description", "")) for spec in properties.values() if isinstance(spec, dict)
    )
    return params, docs


def build_catalog(tools: list[BaseTool]) -> list[CatalogEntry]:
    """One entry per tool the program is allowed to call, name first."""
    entries: list[CatalogEntry] = []
    for tool in sorted(tools, key=lambda t: t.name):
        params, param_docs = _schema_fields(tool)
        entries.append(
            CatalogEntry(
                name=tool.name,
                description=" ".join((getattr(tool, "description", "") or "").split()),
                params=params,
                param_docs=param_docs,
            )
        )
    return entries


def _tokens(text: str) -> set[str]:
    return set(_WORDS.findall(text.lower()))


def score(entry: CatalogEntry, query: str, tokens: set[str]) -> float:
    q = query.lower().strip()
    name = entry.name.lower()
    name_tokens = _tokens(entry.name)
    param_tokens = _tokens(" ".join(entry.params))
    desc_tokens = _tokens(entry.description)
    doc_tokens = _tokens(entry.param_docs)
    total = 0.0
    if q and (name == q or q in name or name in q):
        total += 8.0
    total += 4.0 * len(tokens & name_tokens)
    total += 2.0 * min(len(tokens & param_tokens), 4)
    total += 1.0 * min(len(tokens & desc_tokens), 6)
    total += 0.5 * min(len(tokens & doc_tokens), 4)
    if total > 0:
        total /= 1.0 + 0.12 * len(desc_tokens)
    return total


def _line(entry: CatalogEntry) -> str:
    signature = f"{entry.name}({', '.join(entry.params)})"
    summary = entry.description.split(". ", 1)[0][:120]
    line = f"{signature} — {summary}" if summary else signature
    return line if len(line) <= 180 else line[:179] + "…"


def search_catalog(tools: list[Any], query: str = "", limit: int = 5) -> str:
    """Return a compact, ranked list of tool signatures for ``query``."""
    entries = build_catalog(list(tools))
    if not entries:
        return "no tools available in this session"
    limit = max(1, min(20, limit))
    if not query.strip():
        shown = entries[:limit]
        head = f"catalog ({len(entries)} tools):"
        return "\n".join([head, *[f"  - {_line(e)}" for e in shown]])
    tokens = _tokens(query)
    ranked = sorted(
        ((score(entry, query, tokens), entry) for entry in entries),
        key=lambda item: (-item[0], item[1].name),
    )
    hits = [entry for value, entry in ranked if value > 0][:limit]
    if not hits:
        return f"no tools matching {query!r}; call find_tool() for the catalog"
    head = f"{len(hits)} tools matching {query!r}:"
    return "\n".join([head, *[f"  - {_line(e)}" for e in hits]])
