"""Retrieval views over a skeleton: a budgeted index, a focus filter, and source windows.

The skeleton answers "what is in this file"; an agent usually asks a narrower question — give
me the shape that fits in N tokens, or the definition called `handle`, or the body of the item
at line 412. These views answer those three questions without a second call.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .skeleton import Item, Skeleton, estimate_tokens, item_line

INDENT = "  "
AT_LINES = 25
TYPES = frozenset(
    {
        "class",
        "struct",
        "impl",
        "trait",
        "interface",
        "enum",
        "union",
        "record",
        "object",
        "module",
        "protocol",
        "type",
        "namespace",
        "container",
        "@interface",
        "fields",
    }
)


@dataclass(frozen=True)
class Row:
    item: Item
    depth: int
    ancestors: tuple[Item, ...]


def rows(skeleton: Skeleton, max_depth: int = 99) -> list[Row]:
    """Every item flattened to (item, depth, ancestors), in source order."""
    found: list[Row] = []

    def visit(items: list[Item], depth: int, chain: tuple[Item, ...]) -> None:
        if depth > max_depth:
            return
        for item in items:
            found.append(Row(item, depth, chain))
            visit(item.children, depth + 1, (*chain, item))

    visit(skeleton.items, 0, ())
    return found


def _public(item: Item) -> bool:
    return not item.name.startswith("_")


VALUES = frozenset({"const", "static", "var", "val", "field", "property"})


def rank(row: Row) -> int:
    """Value order: top-level types, public functions, private functions, constants, methods."""
    if row.depth == 0 and row.item.kind in TYPES:
        return 0
    if row.depth == 0 and row.item.kind not in VALUES:
        return 1 if _public(row.item) else 2
    if row.depth == 0:
        return 3
    if row.depth == 1:
        return 4 if _public(row.item) else 5
    return 6


def _tokens(text: str) -> int:
    return estimate_tokens(text + "\n")


def header(skeleton: Skeleton) -> str:
    return f"{skeleton.path} · {skeleton.total_lines} lines"


def matcher(pattern: str) -> re.Pattern[str]:
    """A case-insensitive regex, or the literal pattern when it is not a valid regex."""
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error:
        return re.compile(re.escape(pattern), re.IGNORECASE)


def matches(row: Row, pattern: re.Pattern[str]) -> bool:
    return bool(pattern.search(row.item.name) or pattern.search(row.item.signature))


def focus_rows(
    skeleton: Skeleton, pattern: re.Pattern[str], max_depth: int = 99
) -> tuple[list[Row], int]:
    """Matching rows plus their ancestors, in source order, each row once."""
    keep: list[Row] = []
    hits: set[int] = set()
    for row in rows(skeleton, max_depth):
        if not matches(row, pattern):
            continue
        hits.add(id(row.item))
        for depth, ancestor in enumerate(row.ancestors):
            keep.append(Row(ancestor, depth, row.ancestors[:depth]))
        keep.append(row)
    seen: set[int] = set()
    unique: list[Row] = []
    for row in keep:
        if id(row.item) not in seen:
            seen.add(id(row.item))
            unique.append(row)
    unique.sort(key=lambda row: (row.item.start, row.depth))
    return unique, len(hits)


def _footer(omitted: list[Row], pattern: str | None) -> str:
    if not omitted:
        return ""
    text = "\n".join(item_line(row.item, row.depth + 1) for row in omitted)
    tail = "raise --budget" if pattern else "narrow with --focus or raise --budget"
    return f"… +{len(omitted)} items ({estimate_tokens(text)} tokens) — {tail}"


def _fit(text: str, budget: int) -> str:
    """Last-resort clamp: a view may be cut mid-line, but it never exceeds the budget."""
    while text and _tokens(text) > budget:
        text = text.encode("utf-8")[: max(1, budget * 4 - 1)].decode("utf-8", "ignore")
        text = text.rstrip("\n")
    return text


def budget_view(
    skeleton: Skeleton, budget: int, max_depth: int = 99, pattern: str | None = None
) -> str:
    """Print items in value order until the budget is reached, then say what was left out."""
    if pattern:
        order, hits = focus_rows(skeleton, matcher(pattern), max_depth)
        if not hits:
            text = f"{header(skeleton)}\n(no items match {pattern!r})"
            return text if _tokens(text) <= budget else _fit(header(skeleton), budget)
    else:
        # value order first, source order inside a value class
        order = sorted(rows(skeleton, max_depth), key=lambda row: (rank(row), row.item.start))

    chosen: list[Row] = []
    for index, row in enumerate(order):
        trial = [*chosen, row]
        text = "\n".join(
            [header(skeleton)]
            + [item_line(item.item, item.depth + 1) for item in trial]
            + [_footer(order[index + 1 :], pattern)]
        )
        if _tokens(text) > budget:
            break
        chosen = trial
    text = "\n".join(
        [header(skeleton)]
        + [item_line(row.item, row.depth + 1) for row in chosen]
        + [_footer(order[len(chosen) :], pattern)]
    )
    return text if _tokens(text) <= budget else _fit(text, budget)


def focus_view(skeleton: Skeleton, pattern: str, max_depth: int = 99) -> str:
    """Only the items matching `pattern`, with their ancestors for context."""
    pattern_obj = matcher(pattern)
    kept, hits = focus_rows(skeleton, pattern_obj, max_depth)
    if not kept:
        return f"{header(skeleton)}\n(no items match {pattern!r} of {skeleton.count()})"
    lines = [header(skeleton)] + [item_line(row.item, row.depth + 1) for row in kept]
    lines.append(f"focus {pattern!r}: {hits} of {skeleton.count()} items")
    return "\n".join(lines)


def item_at(skeleton: Skeleton, line: int, pattern: str | None = None) -> Row | None:
    """The innermost item whose span contains `line` (optionally: that also matches)."""
    pattern_obj = matcher(pattern) if pattern else None
    best: Row | None = None
    for row in rows(skeleton):
        item = row.item
        if not (item.start <= line <= item.end):
            continue
        if pattern_obj is not None and not matches(row, pattern_obj):
            continue
        if best is None or row.depth > best.depth:
            best = row
    return best


def window_view(
    text: str, skeleton: Skeleton, start: int, end: int, title: str | None = None
) -> str:
    """Source lines `start`-`end` with line numbers, under the file's header."""
    lines = text.splitlines()
    end = min(end, len(lines))
    width = max(4, len(str(end)))
    lines_out = [header(skeleton)]
    if title:
        lines_out.append(title)
    lines_out.extend(f"{number:>{width}}  {lines[number - 1]}" for number in range(start, end + 1))
    return "\n".join(lines_out)


def at_view(
    text: str, skeleton: Skeleton, line: int, limit: int = AT_LINES, pattern: str | None = None
) -> str | None:
    """The body of the item containing `line`, clipped to `limit` source lines."""
    row = item_at(skeleton, line, pattern)
    if row is None:
        return None
    item = row.item
    start = item.start if line <= item.start + limit - 1 else max(item.start, line - limit // 2)
    end = min(item.end, start + limit - 1)
    title = f"{item.kind} {item.name} @ L{item.start}-{item.end}"
    if start > item.start or end < item.end:
        title += f" · showing L{start}-{end} of {item.end - item.start + 1} lines"
    return window_view(text, skeleton, start, end, title)
