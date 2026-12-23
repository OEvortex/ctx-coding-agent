"""The shell page controller: when the page is open, which frame it drew.

The page itself (:class:`ShellBoard`) is pure layout. This controller owns the
state the app used to: whether the page is open, the frame and width of the last
paint, and the routing of a key to the page or back to the composer.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from ctx.code.tui.page import PageHost

if TYPE_CHECKING:
    from ctx.code.tui.shell import ShellBoard


class ShellPage:
    """This session's jobs, open as a whole page, or closed.

    ``board`` is :data:`None` while the page is closed. The app routes a key here
    before the composer, and only sees it if :meth:`key` returns ``False``.
    """

    def __init__(self, host: PageHost) -> None:
        self._host = host
        self.board: ShellBoard | None = None
        self.frame: list[str] = []
        self.cols = 0
        self._cwd = ""

    @property
    def open(self) -> bool:
        return self.board is not None

    # -- the app's entry points --------------------------------------------

    def show(self, cwd: str) -> None:
        """Open the page on the jobs of the session rooted at ``cwd``."""
        from ctx.code.tui.shell import ShellBoard

        self._cwd = cwd
        if self.board is None:
            self.board = ShellBoard()
        self.refresh()
        self._host._draw(force=True)

    def close(self) -> None:
        if self.board is not None:
            self.board = None
            self.frame = []
            self._host._draw(force=True)

    def refresh(self) -> None:
        """Take a fresh snapshot of the job registry into the open page."""
        board = self.board
        if board is None:
            return
        from ctx.code.tui.shell import snapshot_from_registry

        board.view = snapshot_from_registry(cwd=self._cwd)
        board.now = time.monotonic()

    def key(self, key: str) -> bool:
        """Route a key to the page. True when the page consumed it."""
        board = self.board
        if board is None:
            return False
        if key == "ctrl+c":
            return False  # the app keeps its own quit
        action = board.key(key)
        if action == "close":
            self.close()
            return True
        if action.startswith("open:"):
            opener = getattr(self._host, "open_terminal", None)
            if callable(opener):
                opener(action.split(":", 1)[1])
            self.refresh()
            self._host._draw()
            return True
        if action not in ("redraw", "ignore"):
            # The page returned a job id: stop that job off the event loop.
            from ctx.code.jobs import REGISTRY

            job = REGISTRY.get(action)
            if job is not None:
                asyncio.get_event_loop().create_task(REGISTRY.kill(job))
            self.refresh()
            self._host._draw()
            return True
        if action == "redraw":
            self.refresh()
            self._host._draw()
        return True

    # -- the frame ---------------------------------------------------------

    def draw(self, rows: int, cols: int) -> None:
        """Paint the page over the whole frame."""
        board = self.board
        if board is None:
            return
        self.refresh()
        frame = board.render(cols, rows)
        self.cols = cols
        self.frame = frame
        self._host.paint_page(frame, cols)


__all__ = ["ShellPage"]
