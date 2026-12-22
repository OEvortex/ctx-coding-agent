"""What a full-page controller needs from the app that hosts it.

A page owns the whole frame: the board, the shell, and the terminal drawer each
lay out their own rows and read the app only for the three things they cannot
know alone -- where to paint, how tall the body was last frame, and how the
frame is coalesced. Keeping that to a protocol is what lets the controllers live
in ``ctx.code.tui`` instead of in the app.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class PageHost(Protocol):
    """The slice of the app a page controller is allowed to touch."""

    #: The last frame's body height, which sizes the drawer's keys.
    _body_rows: int

    def _draw(self, *, force: bool = False) -> None:
        """Ask for a repaint (coalesced while a batch is open)."""
        ...

    def paint_page(self, frame: list[str], cols: int) -> None:
        """Put one page's rows on the terminal and cache them for hit-testing."""
        ...


__all__ = ["PageHost"]
