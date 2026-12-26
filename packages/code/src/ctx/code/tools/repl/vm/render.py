"""Pure helpers shared by the CPython kernel and the host.

Nothing here imports ``ctx`` or touches the network, so the kernel process can load this
file by path without paying for the whole agent import tree. It covers the three things
both sides need the same answer for: describing a live value for the ``state:`` footer and
table, ranking the tool catalog for discovery, and formatting option errors.
"""

from __future__ import annotations

import builtins
import sys
import types
from collections import deque
from collections.abc import Iterable, Mapping
from itertools import islice

PREVIEW_CHARS = 60
FOOTER_CHARS = 200
STATE_LIMIT = 6
_SAMPLES = 3
_ITEM_CHARS = 12
_SIZE_CAP = 1 << 40
_SEQUENCES = (list, tuple, set, frozenset, deque)
_COUNTED = (*_SEQUENCES, dict, str, bytes, bytearray)
_KIND_ORDER = {"value": 0, "class": 1, "callable": 2, "module": 3}
_PREFIX = "state: "


def _safe[T](call, default: T) -> T:
    try:
        return call()
    except BaseException:  # noqa: BLE001 - hostile values may raise anything
        return default


def _clip(text: object, limit: int) -> str:
    if not isinstance(text, str) or limit <= 0:
        return ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _short_repr(value: object, limit: int) -> str:
    text = _safe(lambda: repr(value), "")
    if not isinstance(text, str):
        return ""
    return _clip(" ".join(text.split()), limit)


def _kind(value: object) -> str:
    if isinstance(value, types.ModuleType):
        return "module"
    if isinstance(value, type) or _safe(lambda: issubclass(type(value), type), False):
        return "class"
    if _safe(lambda: callable(value), False):
        return "callable"
    return "value"


def _type_name(value: object) -> str:
    if isinstance(value, types.ModuleType):
        return "module"
    if isinstance(value, type):
        return _safe(lambda: str(getattr(value, "__name__", "")), "") or "type"
    if _safe(lambda: issubclass(type(value), type), False):
        return _safe(lambda: str(getattr(value, "__name__", "")), "") or "type"
    name = str(_safe(lambda: type(value).__name__, ""))
    return name or "object"


def _count(value: object) -> int | None:
    if not isinstance(value, _COUNTED):
        return None
    count = _safe(lambda: len(value), -1)
    return count if isinstance(count, int) and count >= 0 else None


def _shape(value: object, count: int | None) -> str:
    if count is None:
        return ""
    if isinstance(value, dict):
        return f"{count} {'key' if count == 1 else 'keys'}"
    if isinstance(value, (bytes, bytearray)):
        return f"{count} {'byte' if count == 1 else 'bytes'}"
    if isinstance(value, str):
        return f"{count} {'char' if count == 1 else 'chars'}"
    return f"{count} {'item' if count == 1 else 'items'}"


def _size(value: object, count: int | None) -> int:
    reported = _safe(lambda: sys.getsizeof(value), 0)
    total = reported if isinstance(reported, int) and 0 < reported <= _SIZE_CAP else 0
    if isinstance(value, (dict, deque)) and count:
        return total + min(count, _SIZE_CAP // 8) * 8
    return total


def _preview(value: object, kind: str) -> str:
    if kind == "module":
        return ""
    if kind in ("callable", "class"):
        return ""
    if isinstance(value, str):
        return _clip(_quoted(value), PREVIEW_CHARS)
    if isinstance(value, (bytes, bytearray)):
        if len(value) <= 24:
            return _clip(_safe(lambda: repr(value), ""), PREVIEW_CHARS)
        return _clip(_safe(lambda: repr(value[:24])[:-1] + "...", ""), PREVIEW_CHARS)
    if isinstance(value, dict):
        pairs = _safe(lambda: list(islice(value.items(), _SAMPLES + 1)), None)
        if pairs is None:
            return ""
        body = ", ".join(
            f"{_short_repr(k, 12)}: {_short_repr(v, 12)}" for k, v in pairs[:_SAMPLES]
        )
        if len(pairs) > _SAMPLES:
            body += ", ..."
        return _clip("{" + body + "}", PREVIEW_CHARS)
    if isinstance(value, _SEQUENCES):
        items = _safe(lambda: list(islice(value, _SAMPLES + 1)), None)
        if items is None:
            return ""
        body = ", ".join(_short_repr(item, _ITEM_CHARS) or "…" for item in items[:_SAMPLES])
        if len(items) > _SAMPLES:
            body += ", ..." if body else "..."
        if isinstance(value, tuple):
            return _clip(f"({body})", PREVIEW_CHARS)
        if isinstance(value, (set, frozenset)):
            return _clip("{" + body + "}", PREVIEW_CHARS)
        return _clip("[" + body + "]", PREVIEW_CHARS)
    return _clip(_short_repr(value, PREVIEW_CHARS), PREVIEW_CHARS)


def _quoted(text: str) -> str:
    limit = PREVIEW_CHARS - 3
    if len(text) <= limit:
        return _safe(lambda: repr(text), "")
    return _safe(lambda: repr(text[:limit])[:-1] + "...'", "")


def describe(name: object, value: object, *, cell: str = "") -> dict[str, object]:
    """One row for the ``state`` table. Never raises, whatever ``value`` is."""
    try:
        kind = _kind(value)
        count = _count(value)
        return {
            "name": name if isinstance(name, str) else str(name),
            "kind": kind,
            "type": _type_name(value),
            "shape": _shape(value, count),
            "size": _size(value, count),
            "preview": _preview(value, kind),
            "cell": cell,
        }
    except BaseException:  # noqa: BLE001 - inspection must never fail a run
        return {
            "name": str(name),
            "kind": "value",
            "type": "object",
            "shape": "",
            "size": 0,
            "preview": "",
            "cell": cell,
        }


def ranked(rows: Iterable[Mapping[str, object]]) -> list[Mapping[str, object]]:
    def key(row: Mapping[str, object]) -> tuple[int, int, int, str]:
        kind = str(row.get("kind", "value"))
        bare = 1 if kind == "value" and not row.get("shape") and not row.get("size") else 0
        size = row.get("size")
        return (
            _KIND_ORDER.get(kind, 0),
            bare,
            -int(size) if isinstance(size, int) else 0,
            str(row.get("name", "")),
        )

    return sorted(rows, key=key)


def format_size(size: object) -> str:
    if not isinstance(size, int) or size <= 0:
        return "-"
    if size < 1024:
        return f"{size} B"
    value = float(size)
    for unit in ("KB", "MB", "GB"):
        value /= 1024.0
        if value < 1024.0:
            return f"{value:.1f} {unit}"
    return f"{value:.1f} GB"


def _entry(row: Mapping[str, object]) -> str:
    kind = str(row.get("kind", "value"))
    name = str(row.get("name", "?"))
    if kind in ("module", "class"):
        return f"{name}={kind}"
    if kind == "callable":
        return f"{name}={row.get('type') or 'callable'}"
    shape = str(row.get("shape") or "")
    if shape:
        return f"{name}={shape}"
    return f"{name}={row.get('type') or 'value'}"


def footer(rows: Iterable[Mapping[str, object]], *, limit: int = STATE_LIMIT) -> str:
    """One ``state: …`` line: the most reusable names, then a name and size total."""
    infos = list(rows)
    if not infos:
        return ""
    total = sum(max(size, 0) for row in infos if isinstance((size := row.get("size")), int))
    tail = f" · {len(infos)} {'name' if len(infos) == 1 else 'names'}, {format_size(total)}"
    entries = [_entry(row) for row in ranked(infos)[:limit]]
    room = FOOTER_CHARS - len(tail)
    kept: list[str] = []
    for entry in entries:
        if len(_PREFIX) + len(", ".join([*kept, entry])) > room:
            break
        kept.append(entry)
    body = _PREFIX + ", ".join(kept)
    if len(kept) < len(entries) and len(body) + 3 <= room:
        body += ", …"
    return body + tail


def table(rows: Iterable[Mapping[str, object]], *, limit: int = 40, width: int = 110) -> str:
    """Aligned ``name kind type shape size preview cell`` rows, header first."""
    infos = list(rows)
    if not infos:
        return ""
    header = ("name", "kind", "type", "shape", "size", "preview", "cell")
    body = [
        (
            str(row.get("name", "")),
            str(row.get("kind", "")),
            str(row.get("type", "")),
            str(row.get("shape") or "-"),
            format_size(row.get("size")),
            str(row.get("preview") or ""),
            str(row.get("cell") or "-"),
        )
        for row in ranked(infos)[: max(0, limit)]
    ]
    caps = (24, 8, 18, 26, 9, 110, 18)
    base = [min(max(len(header[i]), *(len(row[i]) for row in body)), caps[i]) for i in range(5)]
    cell_width = min(18, max(len(header[6]), *(len(row[6]) for row in body)))
    fixed = 7
    preview_width = width - sum(base) - cell_width - 2 - 2 * (fixed - 1)
    if preview_width < 8:
        base = base[:5]
        cell_width = 0
        fixed = 5
        preview_width = width - sum(base) - 2 * (fixed - 1)
    preview = min(max(8, preview_width), max(len(header[5]), *(len(row[5]) for row in body)))
    widths = [*base, preview, cell_width]
    align = ("<", "<", "<", "<", ">", "<", "<")
    lines: list[str] = []
    for row in [header, *body]:
        rendered = [
            f"{_clip(cell, widths[i]):{align[i]}{widths[i]}}" for i, cell in enumerate(row)
        ]
        lines.append("  ".join(rendered).rstrip()[:width])
    return "\n".join(lines)


# -- catalog search -------------------------------------------------------

_WORD_CHARS: list[bool] = []


def _tokens(text: str) -> set[str]:
    out: set[str] = set()
    word: list[str] = []
    for ch in text.lower():
        if ch.isalnum() or ch == "_":
            word.append(ch)
        elif word:
            out.add("".join(word))
            word = []
    if word:
        out.add("".join(word))
    return out


def _params(entry: Mapping[str, object]) -> list[str]:
    raw = entry.get("params")
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw]
    return []


def signature(entry: Mapping[str, object]) -> str:
    return f"{entry.get('name', '')}({', '.join(_params(entry))})"


def score(entry: Mapping[str, object], query: str, tokens: set[str]) -> float:
    q = query.lower().strip()
    name = str(entry.get("name", "")).lower()
    name_tokens = _tokens(str(entry.get("name", "")))
    param_tokens = _tokens(" ".join(_params(entry)))
    desc_tokens = _tokens(str(entry.get("description", "")))
    doc_tokens = _tokens(str(entry.get("param_docs", "")))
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


def _line(entry: Mapping[str, object]) -> str:
    signature_text = signature(entry)
    summary = str(entry.get("description", "")).split(". ", 1)[0][:120]
    line = f"{signature_text} — {summary}" if summary else signature_text
    return line if len(line) <= 180 else line[:179] + "…"


def search_catalog(
    entries: Iterable[Mapping[str, object]], query: str = "", limit: int = 5, page: int = 0
) -> str:
    """Ranked catalog listing: an empty query lists the catalog, a query ranks by name."""
    items = list(entries)
    if not items:
        return "no tools available in this session"
    limit = max(1, min(20, int(limit)))
    page = max(0, int(page))
    if not str(query).strip():
        shown = items[page * limit : (page + 1) * limit]
        head = f"catalog ({len(items)} tools)"
        if page:
            head += f" · page {page + 1}"
        return "\n".join([head + ":", *[f"  - {_line(e)}" for e in shown]]) if shown else head
    tokens = _tokens(str(query))
    ranked_items = sorted(
        ((score(e, str(query), tokens), e) for e in items),
        key=lambda item: (-item[0], str(item[1].get("name", ""))),
    )
    hits = [(value, entry) for value, entry in ranked_items if value > 0]
    page_hits = hits[page * limit : (page + 1) * limit]
    if not hits:
        return f"no tools matching {query!r}; call find_tool() for the catalog"
    head = f"{len(hits)} tools matching {query!r}:"
    return "\n".join([head, *[f"  - {_line(entry)}" for _, entry in page_hits]])


def api_catalog(entries: Iterable[Mapping[str, object]], target: object = None) -> str:
    """One compact listing for ``api(...)``: a tool by name, a namespace, or a search."""
    items = list(entries)
    if isinstance(target, Mapping):
        query = str(target.get("query") or "")
        namespace = str(target.get("namespace") or "")
        if namespace:
            items = [
                item
                for item in items
                if str(item.get("name", "")).startswith(namespace + ".")
                or str(item.get("namespace", "")) == namespace
            ]
        return search_catalog(items, query, limit=int(target.get("limit") or 10))
    if isinstance(target, str) and target.strip():
        text = target.strip()
        exact = [item for item in items if item.get("name") == text]
        if exact:
            entry = exact[0]
            description = str(entry.get("description") or "")
            return f"{signature(entry)}" + (f"\n{description}" if description else "")
        scoped = [
            item
            for item in items
            if str(item.get("name", "")).startswith(text + ".")
            or str(item.get("namespace", "")) == text
        ]
        if scoped:
            return "\n".join(signature(item) for item in scoped)
        return search_catalog(items, text, limit=10)
    return search_catalog(items, limit=20)


def describe_tool(entries: Iterable[Mapping[str, object]], name: object) -> str:
    for entry in entries:
        if entry.get("name") == name:
            lines = [signature(entry)]
            description = str(entry.get("description") or "")
            if description:
                lines.append(description)
            params = _params(entry)
            docs = str(entry.get("param_docs") or "")
            if params:
                lines.append(f"parameters: {', '.join(params)}")
            if docs:
                lines.append(f"notes: {docs}")
            return "\n".join(lines)
    return f"no tool named {name!r}"


def describe_namespace(entries: Iterable[Mapping[str, object]], name: object) -> str:
    text = str(name or "")
    scoped = [
        entry
        for entry in entries
        if str(entry.get("namespace", "")) == text
        or str(entry.get("name", "")).startswith(text + ".")
    ]
    if not scoped:
        return f"no namespace named {name!r}"
    return "\n".join(signature(entry) for entry in scoped)


__all__ = [
    "FOOTER_CHARS",
    "PREVIEW_CHARS",
    "STATE_LIMIT",
    "api_catalog",
    "describe",
    "describe_namespace",
    "describe_tool",
    "footer",
    "format_size",
    "ranked",
    "search_catalog",
    "signature",
    "table",
]

_BUILTINS = builtins
