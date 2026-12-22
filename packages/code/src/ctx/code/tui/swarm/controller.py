"""The swarm board controller: the page, and the worker asks it answers.

:class:`SwarmBoard` is pure layout. This controller owns what the app used to:
whether the board is open, the frame the mouse hit-tests against, the asks
workers are waiting on, and the tools already allowed for this swarm.
"""

from __future__ import annotations

import time
from contextlib import suppress
from typing import Any

from ctx.code.tui.page import PageHost


class SwarmPage:
    """The room this conversation is running, open as a whole page, or closed.

    ``asks`` holds worker tool calls waiting on you, oldest first; ``allowed``
    holds the tools you already allowed, a decision that outlives one member.
    """

    def __init__(self, host: PageHost) -> None:
        self._host = host
        self.board: Any = None
        self.frame: list[str] = []
        self.cols = 0
        self.rows = 0
        self.asks: list[Any] = []
        self.allowed: set[str] = set()
        self._hook: Any = None

    @property
    def open(self) -> bool:
        return self.board is not None

    # -- the app's entry points --------------------------------------------

    def show(self, hook: Any) -> None:
        """Open the board, routing worker approvals to ``hook``."""
        from ctx.code.tui import swarm as swarm_page

        self._hook = hook
        if self.board is None:
            self.board = swarm_page.SwarmBoard()
        self.refresh()
        self._host._draw(force=True)

    def close(self) -> None:
        if self.board is not None:
            self.board = None
            self.deny_pending()
            self._host._draw(force=True)

    def refresh(self) -> None:
        """Take a fresh snapshot of the live swarm, if this conversation has one."""
        from ctx.code.swarm import peek_engine
        from ctx.code.tui.swarm import snapshot_from_engine

        board = self.board
        if board is None:
            return
        engine = None
        with suppress(Exception):
            engine = peek_engine()
        if engine is not None and self._hook is not None:
            # Watching the board is opting in to reviewing what workers run. The
            # hook is re-installed every frame because a killed swarm takes its
            # engine with it and a new one gets a fresh object.
            engine.approval_hook = self._hook
        # The previous snapshot is offered as a starting point: posts and
        # finished calls carry over, so a redraw costs what changed, not the
        # whole room's history.
        board.view = snapshot_from_engine(engine, previous=board.view)
        board.now = time.monotonic()
        if board.follow:
            board.seen_head = board.view.head

    def key(self, key: str) -> bool:
        """Route a key to the board. True when the board consumed it."""
        board = self.board
        if board is None:
            return False
        if key == "ctrl+c":
            return False  # the app keeps its own quit
        if key == "alt+s":
            self.close()
            return True
        action = board.key(key)
        if action == "close":
            self.close()
            return True
        if action in ("approve", "allow", "deny"):
            self.answer(action)
            return True
        if action == "redraw":
            self.refresh()
            self._host._draw()
            return True
        return True

    def mouse(self, key: str) -> None:
        """GUI-style clicking on the board: members, channels, ask, wheel."""
        board = self.board
        if board is None:
            return
        result = board.handle_mouse(key, self.frame, self.cols)
        if result in ("approve", "allow", "deny"):
            self.answer(result)
        self._host._draw(force=True)

    # -- worker permissions ------------------------------------------------

    async def approval(self, member: Any, event: Any) -> Any:
        """A worker wants to run a tool while the board is up: ask the human.

        The hook is only installed while the board is open, so watching a swarm is
        what makes its workers wait on you; with the page closed they go back to
        approving themselves, which is the difference the page is worth.
        """
        from ctx.core import ApprovalResponse

        name = getattr(member, "name", "worker")
        label = str(getattr(event, "tool_name", "") or "tool")
        if label in self.allowed or self.board is None:
            return ApprovalResponse.APPROVE
        target = " ".join(str(getattr(event, "display", "") or "").split())
        self.asks.append((name, label, target, event))
        self.pump_asks()
        try:
            return await event.future
        except Exception:  # noqa: BLE001
            return ApprovalResponse.DENY

    def pump_asks(self) -> None:
        """Show the oldest unanswered ask, if the page has room for one."""
        from ctx.code.tui.swarm import Ask

        board = self.board
        if board is None or board.ask is not None or not self.asks:
            return
        name, label, target, _event = self.asks[0]
        board.ask = Ask(member=name, label=label, target=target)
        self._host._draw()

    def answer(self, choice: str) -> None:
        """Resolve the ask on the page: approve, allow this tool for the swarm, deny."""
        from ctx.core import ApprovalResponse

        board = self.board
        if board is None or board.ask is None or not self.asks:
            return
        _name, label, _target, event = self.asks.pop(0)
        if choice == "allow":
            self.allowed.add(label)
        decision = ApprovalResponse.DENY if choice == "deny" else ApprovalResponse.APPROVE
        board.ask = None
        if event.future is not None and not event.future.done():
            event.future.set_result(decision)
        self.pump_asks()

    def deny_pending(self) -> None:
        """Leaving the board answers nothing, so the safe answer is no."""
        from ctx.core import ApprovalResponse

        for _name, _label, _target, event in self.asks:
            if event.future is not None and not event.future.done():
                event.future.set_result(ApprovalResponse.DENY)
        self.asks.clear()

    # -- the frame ---------------------------------------------------------

    def draw(self, rows: int, cols: int) -> None:
        """Paint the board over the whole frame."""
        board = self.board
        if board is None:
            return
        self.refresh()
        frame = board.render(cols, rows)
        self.rows = rows
        self.frame = frame
        self.cols = cols
        self._host.paint_page(frame, cols)


__all__ = ["SwarmPage"]
