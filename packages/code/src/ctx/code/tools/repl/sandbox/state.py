"""What a session's namespace holds: a one-pass, never-raising description of live values.

This runs against whatever a program left behind — host objects with a hostile ``__repr__``
or ``__len__``, containers nested thousands of levels deep, foreign proxies whose every
attribute returns the proxy itself, or a lazy object that would materialise gigabytes if it
were ever sized. So every inspection is wrapped, ``repr`` and ``len`` are asked of a value
at most once, ``len`` is only ever asked of builtin containers, instance attributes are read
through ``object.__getattribute__`` (never through a proxy's ``__getattribute__``), and the
size an object reports is capped. Nothing in this module raises.

    from ctx.code.tools.repl.sandbox.state import footer, table

    print(footer({"rows": rows, "parse": parse, "json": json_module}))
    # state: rows=1200 items · parse=function · json=module · 3 names, 214.7 KB
"""

from __future__ import annotations

import sys
import types
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sized
from dataclasses import dataclass
from itertools import islice
from typing import Any, cast

from ctx.code.tools.repl.sandbox.interp import BoundMethod, Class, Function, Instance, TypeOf
from ctx.code.tools.repl.sandbox.interp import Module as GuestModule

#: Longest single-line preview kept for a value.
PREVIEW_CHARS = 60
#: Longest state footer line.
FOOTER_CHARS = 200
#: Sample size when repr-ing the inside of a container.
_SAMPLES = 3
#: Characters allowed per sampled item.
_ITEM_CHARS = 12
#: Nothing real is bigger than this; a hostile ``__sizeof__`` may claim otherwise.
_SIZE_CAP = 1 << 40
#: What one element of a builtin container costs on top of the container's size.
_BYTES_PER_REF = 8
#: Containers whose length we will ask for.
_SEQUENCES = (list, tuple, set, frozenset, deque)
_COUNTED = (*_SEQUENCES, dict, str, bytes, bytearray)
#: Display order of kinds in the footer and the table (modules last).
_KIND_ORDER = {"value": 0, "class": 1, "callable": 2, "module": 3}
_PREFIX = "state: "


@dataclass(slots=True)
class NameInfo:
    """One namespace entry, described by bounded inspection only."""

    name: str
    kind: str  # "module" | "callable" | "class" | "value"
    type_name: str
    shape: str  # "" | "120 items" | "3 keys" | "1200 rows x 4 cols"
    size: int  # best-effort bytes, 0 when unknown
    preview: str  # single-line repr, <= 60 chars, "" when not useful
    cell: str = ""  # provenance: "c3" or "cell:load_rows"


def describe(name: str, value: object, *, cell: str = "") -> NameInfo:
    """Describe one value. Never raises, whatever ``value`` is."""
    try:
        kind = _kind(value)
        count = _count(value)
        return NameInfo(
            name=_name(name),
            kind=kind,
            type_name=_type_name(value),
            shape=_shape(value, count),
            size=_size(value, count if isinstance(value, (*_SEQUENCES, dict)) else 0),
            preview=_preview(value, kind),
            cell=_name(cell),
        )
    except BaseException:
        return _blank(name, value)


def describe_all(
    namespace: Mapping[str, object],
    *,
    skip: Iterable[str] = (),
    cells: Mapping[str, str] | None = None,
) -> list[NameInfo]:
    """Describe every entry of ``namespace`` in mapping order, minus ``skip``."""
    hidden = _hidden(skip)
    infos: list[NameInfo] = []
    for name, value in _items(namespace):
        if name in hidden:
            continue
        cell = ""
        if cells is not None:
            try:
                cell = _name(cells.get(name, ""))
            except BaseException:
                cell = ""
        infos.append(describe(_name(name), value, cell=cell))
    return infos


def footer(namespace: Mapping[str, object], *, limit: int = 6, skip: Iterable[str] = ()) -> str:
    """One ``state: …`` line: the most reusable names, then a name and size total."""
    infos = describe_all(namespace, skip=skip)
    if not infos:
        return ""
    total = sum(max(info.size, 0) for info in infos)
    tail = f" · {len(infos)} {'name' if len(infos) == 1 else 'names'}, {_format_size(total)}"
    entries = [_entry(info) for info in _ranked(infos)[: _cap(limit, 6)]]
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


def table(
    namespace: Mapping[str, object],
    *,
    limit: int = 40,
    width: int = 110,
    skip: Iterable[str] = (),
    cells: Mapping[str, str] | None = None,
) -> str:
    """Aligned ``name kind type shape size preview`` rows, header first, bounded by width.

    Passing ``cells`` adds a final ``cell`` column with each name's provenance.
    """
    width = _width(width)
    infos = describe_all(namespace, skip=skip, cells=cells)
    if not infos:
        return ""
    with_cells = cells is not None and any(info.cell for info in infos)
    rows = [
        (
            info.name,
            info.kind,
            info.type_name,
            info.shape or "-",
            _format_size(info.size),
            info.preview,
            info.cell or "-",
        )
        for info in _ranked(infos)[: _cap(limit)]
    ]
    header = ("name", "kind", "type", "shape", "size", "preview", "cell")
    caps = (24, 8, 18, 26, 9, 110, 18)
    base = [min(max(len(header[i]), *(len(row[i]) for row in rows)), caps[i]) for i in range(5)]
    cell_width = min(18, max(len(header[6]), *(len(row[6]) for row in rows))) if with_cells else 0
    fixed = 7 if with_cells else 6
    preview_width = width - sum(base) - cell_width - (2 if with_cells else 0) - 2 * (fixed - 1)
    columns = fixed if preview_width >= 8 else 5
    preview = min(max(8, preview_width), max(len(header[5]), *(len(row[5]) for row in rows)))
    widths = [*base, preview, cell_width] if with_cells else [*base, preview]
    align = ("<", "<", "<", "<", ">", "<", "<")
    lines: list[str] = []
    for row in [header[:columns], *[r[:columns] for r in rows]]:
        rendered = [
            f"{_clip(cell, widths[i]):{align[i]}{widths[i]}}" for i, cell in enumerate(row)
        ]
        lines.append("  ".join(rendered).rstrip()[:width])
    return "\n".join(lines)


# -- inspection -----------------------------------------------------------


def _kind(value: object) -> str:
    if isinstance(value, (GuestModule, types.ModuleType)):
        return "module"
    if isinstance(value, (Class, TypeOf)) or _safe(lambda: issubclass(type(value), type), False):
        return "class"
    if isinstance(value, (Function, BoundMethod)):
        return "callable"
    return "callable" if _safe(lambda: callable(value), False) else "value"


def _type_name(value: object) -> str:
    if isinstance(value, Instance):
        return _safe(lambda: str(value.cls.name), "") or "instance"
    if isinstance(value, (GuestModule, types.ModuleType)):
        return "module"
    if isinstance(value, (Function, BoundMethod)):
        return "function"
    if isinstance(value, Class):
        return _safe(lambda: str(value.name), "") or "type"
    if isinstance(value, TypeOf):
        return "type"
    if _safe(lambda: issubclass(type(value), type), False):
        return _safe(lambda: getattr(value, "__name__", ""), "") or "type"
    name = _safe(lambda: type(value).__name__, "")
    return name if isinstance(name, str) and name else "object"


def _count(value: object) -> int | None:
    """``len`` for builtin containers only, so a lazy object is never materialised."""
    if not isinstance(value, _COUNTED):
        return None
    count = _safe(lambda: len(cast(Sized, value)), -1)
    return count if isinstance(count, int) and count >= 0 else None


def _shape(value: object, count: int | None) -> str:
    grid = _grid(value)
    if grid is not None:
        rows, cols = grid
        return f"{rows} {'row' if rows == 1 else 'rows'} x {cols} {'col' if cols == 1 else 'cols'}"
    if count is None:
        return ""
    if isinstance(value, dict):
        return f"{count} {'key' if count == 1 else 'keys'}"
    if isinstance(value, (bytes, bytearray)):
        return f"{count} {'byte' if count == 1 else 'bytes'}"
    if isinstance(value, str):
        return f"{count} {'char' if count == 1 else 'chars'}"
    return f"{count} {'item' if count == 1 else 'items'}"


def _grid(value: object) -> tuple[int, int] | None:
    """A ``rows x cols`` shape, read only where reading it cannot run user code."""
    ty = type(value)
    for base in _safe(lambda: ty.__mro__, ()):
        grid = _as_grid(_safe(lambda base=base: base.__dict__.get("shape"), None))
        if grid is not None:
            return grid
    attrs = _safe(lambda: object.__getattribute__(value, "__dict__"), None)
    if isinstance(attrs, Mapping):
        return _as_grid(_safe(lambda: attrs["shape"], None))
    return None


def _as_grid(datum: object) -> tuple[int, int] | None:
    if type(datum) not in (tuple, list):
        return None
    if len(cast(Sized, datum)) != 2:
        return None
    rows, cols = cast(tuple[object, object], datum)
    if isinstance(rows, bool) or isinstance(cols, bool):
        return None
    if isinstance(rows, int) and isinstance(cols, int) and rows >= 0 and cols >= 0:
        return (rows, cols)
    return None


def _size(value: object, refs: int | None) -> int:
    reported = _safe(lambda: sys.getsizeof(value), 0)
    total = reported if isinstance(reported, int) and 0 < reported <= _SIZE_CAP else 0
    if not isinstance(refs, int) or refs <= 0:
        return total
    return total + min(refs, _SIZE_CAP // _BYTES_PER_REF) * _BYTES_PER_REF


def _preview(value: object, kind: str) -> str:
    if kind == "module":
        return ""
    if isinstance(value, Instance):
        return _clip(_instance_preview(value), PREVIEW_CHARS)
    if kind in ("callable", "class"):
        return ""
    if isinstance(value, str):
        return _clip(_text_repr(value), PREVIEW_CHARS)
    if isinstance(value, (bytes, bytearray)):
        return _clip(_bytes_repr(value), PREVIEW_CHARS)
    if isinstance(value, dict):
        return _clip(_mapping_repr(value), PREVIEW_CHARS)
    if isinstance(value, _SEQUENCES):
        return _clip(_sequence_repr(value), PREVIEW_CHARS)
    return _clip(_short_repr(value, PREVIEW_CHARS), PREVIEW_CHARS)


def _instance_preview(value: Instance) -> str:
    name = _safe(lambda: str(value.cls.name), "")
    attrs = _safe(lambda: value.attrs, None)
    if not isinstance(attrs, dict):
        return f"{name}()" if name else ""
    pairs = _safe(lambda: list(attrs.items())[:_SAMPLES], [])
    body = ", ".join(
        f"{key if isinstance(key, str) else _short_repr(key, 8)}={_short_repr(item, _ITEM_CHARS)}"
        for key, item in pairs
    )
    total = _safe(lambda: len(attrs), len(pairs))
    if total > len(pairs):
        body += ", ..."
    return f"{name}({body})"


def _text_repr(text: str) -> str:
    limit = PREVIEW_CHARS - 3
    if len(text) <= limit:
        return _safe(lambda: repr(text), "")
    return _quoted_tail(_safe(lambda: repr(text[:limit]), ""))


def _bytes_repr(value: bytes | bytearray) -> str:
    if len(value) <= 24:
        return _safe(lambda: repr(value), "")
    return _quoted_tail(_safe(lambda: repr(value[:24]), ""))


def _quoted_tail(text: object) -> str:
    if not isinstance(text, str) or not text:
        return ""
    quote = text[0] if text[0] in "'\"" else ""
    if quote and text.endswith(quote):
        return text[:-1] + "..." + quote
    return text


def _mapping_repr(value: Mapping[object, object]) -> str:
    pairs = _safe(lambda: list(islice(value.items(), _SAMPLES + 1)), None)
    if pairs is None:
        return ""
    parts = [f"{_short_repr(key, 12)}: {_short_repr(item, 12)}" for key, item in pairs[:_SAMPLES]]
    body = ", ".join(parts)
    if len(pairs) > _SAMPLES:
        body += ", ..."
    return "{" + body + "}"


def _sequence_repr(value: object) -> str:
    items = _safe(lambda: list(islice(cast(Iterable[object], value), _SAMPLES + 1)), None)
    if items is None:
        return ""
    body = ", ".join(_short_repr(item, _ITEM_CHARS) or "…" for item in items[:_SAMPLES])
    if len(items) > _SAMPLES:
        body += ", ..." if body else "..."
    if isinstance(value, tuple):
        return f"({body})"
    if isinstance(value, (set, frozenset)):
        return "{" + body + "}"
    return "[" + body + "]"


def _short_repr(value: object, limit: int) -> str:
    text = _safe(lambda: repr(value), "")
    if not isinstance(text, str):
        return ""
    return _clip(" ".join(text.split()), limit)


def _clip(text: object, limit: int) -> str:
    if not isinstance(text, str) or limit <= 0:
        return ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


# -- rendering ------------------------------------------------------------


def _ranked(infos: list[NameInfo]) -> list[NameInfo]:
    def key(info: NameInfo) -> tuple[int, int, int, str]:
        kind = _KIND_ORDER.get(info.kind, 0)
        bare = 1 if info.kind == "value" and not info.shape and not info.size else 0
        return (kind, bare, -max(info.size, 0), info.name)

    return sorted(infos, key=key)


def _entry(info: NameInfo) -> str:
    if info.kind in ("module", "class"):
        return f"{info.name}={info.kind}"
    if info.kind == "callable":
        return f"{info.name}={info.type_name or 'callable'}"
    if info.shape:
        return f"{info.name}={info.shape}"
    return f"{info.name}={info.type_name or 'value'}"


def _blank(name: object, value: object) -> NameInfo:
    """The last-resort row for a value that defeated every guarded inspection."""
    type_name = _safe(lambda: type(value).__name__, "")
    return NameInfo(
        name=_name(name),
        kind="value",
        type_name=type_name if isinstance(type_name, str) and type_name else "object",
        shape="",
        size=0,
        preview="",
    )


def _format_size(size: int) -> str:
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


# -- hostile-input plumbing -----------------------------------------------


def _safe[T](call: Callable[[], T], default: T) -> T:
    """Run one inspection step; a value may raise anything at all, including BaseException."""
    try:
        return call()
    except BaseException:
        return default


def _name(name: object) -> str:
    return name if isinstance(name, str) else _safe(lambda: str(name), "") or "?"


def _hidden(skip: Iterable[str]) -> frozenset[str]:
    names = _safe(lambda: frozenset(skip), frozenset())
    return frozenset(name for name in names if isinstance(name, str))


def _items(namespace: Mapping[str, object]) -> list[tuple[Any, Any]]:
    pairs = _safe(lambda: [(name, value) for name, value in namespace.items()], [])
    return pairs if isinstance(pairs, list) else []


def _cap(limit: object, default: int = 40) -> int:
    if isinstance(limit, int) and not isinstance(limit, bool):
        return max(limit, 0)
    return default


def _width(width: object) -> int:
    if isinstance(width, int) and not isinstance(width, bool):
        return max(width, 1)
    return 110
