"""A live REPL view of the ``run_python`` namespace, published for TUI plugins.

This module holds only plain data and never imports vx or the terminal UI, so headless
runs and tests can publish snapshots without mounting any plugin. A plugin reads
:func:`snapshot` on each paint and draws whatever its configuration asks for.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ctx.code.tools.repl.sandbox.state import describe_all

#: Most live names kept in a snapshot; the UI applies its own smaller display cap.
MAX_ENTRIES = 20


@dataclass(frozen=True)
class LiveName:
    name: str
    type_name: str
    shape: str
    size: str
    cell: str

    def row(self, width: int) -> str:
        middle = self.shape or self.type_name
        tail = " · ".join(part for part in (self.size, self.cell) if part)
        text = f"{self.name}  {middle}" + (f"  {tail}" if tail else "")
        return text if len(text) <= width else text[: max(1, width - 1)] + "…"


@dataclass(frozen=True)
class Snapshot:
    entries: tuple[LiveName, ...] = ()
    cell: str = ""


_EMPTY = Snapshot()
_CURRENT = _EMPTY


def _size_label(size: int) -> str:
    if size <= 0:
        return ""
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return ""


def publish(session: Any) -> Snapshot:
    """Capture the session's live names and their cell provenance."""
    global _CURRENT
    infos = describe_all(session.namespace(), cells=session.provenance())
    ordered = sorted(infos, key=lambda i: (not (i.shape or i.size), -max(i.size, 0), i.name))
    entries = tuple(
        LiveName(
            name=info.name,
            type_name=info.type_name,
            shape=info.shape,
            size=_size_label(info.size),
            cell=info.cell,
        )
        for info in ordered[:MAX_ENTRIES]
    )
    cells = session.cells()
    cell = cells[-1].label if cells else ""
    _CURRENT = Snapshot(entries, cell)
    return _CURRENT


def snapshot() -> Snapshot:
    """The most recently published REPL snapshot (empty before the first run)."""
    return _CURRENT


def clear() -> None:
    """Forget the snapshot when the session ends."""
    global _CURRENT
    _CURRENT = _EMPTY


__all__ = ["LiveName", "Snapshot", "clear", "publish", "snapshot"]
