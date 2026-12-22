"""One suspension mechanism for everything that can park an execution.

Naively, three things need to hand control back to someone else and later continue exactly where
they stopped: a generator's ``yield``, a host function call waiting for the host's answer, and an
``await`` (phase P4). They differ only in *what they wait for*, so they share machinery here:

* :class:`Handoff` is the rendezvous. The body side calls :meth:`Handoff.park` with the event it is
  publishing and blocks; the consumer side calls :meth:`Handoff.resume` with a reply and blocks for
  the next event. Exactly one side runs at a time, which is what makes a recursive tree-walk
  suspendable without turning every evaluator function into a Python generator.
* :class:`Suspension` is the *record* of a park: the kind, the frame chain that parked, the source
  range, and the payload the other side receives. Capturing it is what phase P3 serialises; today
  it is registered only when a caller asks the interpreter to capture
  (`Interpreter.capture_suspensions`), so the common path pays nothing.

Generators are the first implementation (kind ``GENERATOR``). Phase P3 wires ``EXTERNAL`` and
``AWAIT`` through the same objects: a host call parks with the call's name and arguments as its
payload, and the snapshot the host sees is that record's frame chain plus its source range.
"""

from __future__ import annotations

import queue
from typing import Any

GENERATOR = "generator"
EXTERNAL = "external"
AWAIT = "await"


class Handoff:
    """A two-way rendezvous between a parked body and its resumer."""

    __slots__ = ("_from_body", "_to_body")

    def __init__(self) -> None:
        self._to_body: queue.Queue[Any] = queue.Queue()
        self._from_body: queue.Queue[Any] = queue.Queue()

    # -- body side ---
    def park(self, payload: Any) -> Any:
        """Publish ``payload`` and block until the resumer answers."""
        self._from_body.put(("event", payload))
        return self._to_body.get()

    def finish(self, result: Any, error: BaseException | None = None) -> None:
        """Report completion: the body will not park again."""
        self._from_body.put(("finish", result, error))

    # -- resumer side ---
    def wait(self) -> tuple:
        """Block until the body publishes an event or a finish record."""
        return self._from_body.get()

    def resume(self, reply: Any) -> None:
        """Answer a parked body."""
        self._to_body.put(reply)

    def close(self) -> None:
        """Nudge a parked body so it unwinds (an abandoned generator, a dead session)."""
        self._to_body.put_nowait(CLOSE)


class _Close:
    __slots__ = ()

    def __repr__(self) -> str:
        return "<close>"


CLOSE = _Close()


class Suspension:
    """The record of one park: what kind, where from, and what the other side receives."""

    __slots__ = ("active", "frame_name", "kind", "payload", "position")

    def __init__(self, kind: str, payload: Any, position: Any, frame_name: str | None) -> None:
        self.kind = kind
        self.payload = payload
        self.position = position
        self.frame_name = frame_name
        self.active = True

    def close(self) -> None:
        self.active = False

    def __repr__(self) -> str:
        return f"Suspension({self.kind!r}, frame={self.frame_name!r}, active={self.active})"
