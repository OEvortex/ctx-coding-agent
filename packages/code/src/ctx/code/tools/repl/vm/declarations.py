"""Model-facing declarations for tools a program can call.

Two renderings of the same catalog: a Python signature per tool (what ``api(...)``
answers with inside the VM) and a budgeted prompt section that lists tool namespaces
the way pi's ``codemodeSection`` does.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from ctx.code.tools.repl.vm.render import signature

CHARS_PER_TOKEN = 4
DEFAULT_SECTION_CHARS = 2_400


def _params(entry: Mapping[str, Any]) -> list[str]:
    raw = entry.get("params")
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw]
    return []


def render_declaration(entry: Mapping[str, Any]) -> str:
    """One tool as a Python declaration with its first description sentence."""
    name = str(entry.get("name") or "")
    params = ", ".join(_params(entry))
    summary = str(entry.get("description") or "").split(". ", 1)[0].strip()
    line = f"def {name}({params}) -> Any:"
    return f"{line}  # {summary}" if summary else line


def namespace_of(entry: Mapping[str, Any]) -> str:
    explicit = str(entry.get("namespace") or "")
    if explicit:
        return explicit
    name = str(entry.get("name") or "")
    return name.split(".", 1)[0] if "." in name else ""


def codemode_section(
    entries: Iterable[Mapping[str, Any]], *, budget_chars: int = DEFAULT_SECTION_CHARS
) -> str:
    """A budgeted section listing the tools scripts can call, grouped by namespace.

    Tools without a namespace are listed first with their declarations; namespaces
    follow with one line each. When the budget runs out, remaining names are listed
    without declarations so the model still knows they exist.
    """
    items = [
        entry
        for entry in entries
        if str(entry.get("name") or "") and str(entry.get("name")) not in {"run_python"}
    ]
    if not items:
        return ""
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    plain: list[Mapping[str, Any]] = []
    for entry in items:
        namespace = namespace_of(entry)
        if namespace:
            grouped.setdefault(namespace, []).append(entry)
        else:
            plain.append(entry)
    budget = max(0, budget_chars)
    lines: list[str] = [
        "Tools a `run_python` script can call as async functions "
        f"(`await {items[0].get('name')!s}(...)`):"
    ]
    used = len(lines[0])
    shown: set[str] = set()
    for entry in plain:
        declaration = render_declaration(entry)
        cost = len(declaration) + 1
        if used + cost <= budget:
            lines.append(declaration)
            shown.add(str(entry.get("name")))
            used += cost
    for namespace in sorted(grouped):
        members = grouped[namespace]
        heading = f"namespace {namespace}: {', '.join(str(m.get('name')) for m in members)}"
        if used + len(heading) + 1 <= budget:
            lines.append(heading)
            used += len(heading) + 1
            for entry in members:
                declaration = render_declaration(entry)
                cost = len(declaration) + 1
                if used + cost <= budget:
                    lines.append(declaration)
                    shown.add(str(entry.get("name")))
                    used += cost
    unlisted = [str(entry.get("name")) for entry in items if str(entry.get("name")) not in shown]
    if unlisted:
        tail = "also callable (ask `api(...)` for signatures): " + ", ".join(unlisted)
        lines.append(tail if used + len(tail) + 1 <= budget else tail[: max(0, budget - used)])
    return "\n".join(lines)


__all__ = [
    "CHARS_PER_TOKEN",
    "DEFAULT_SECTION_CHARS",
    "codemode_section",
    "namespace_of",
    "render_declaration",
    "signature",
]
