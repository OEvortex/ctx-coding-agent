"""Generators.

A sandbox generator function runs its body in a dedicated thread that hands control back and forth
through a pair of queues: ``yield`` parks the body and returns whatever ``send()`` delivered.
Suspending a recursive tree-walk mid-expression needs a continuation, and a hand-off thread *is*
one, without making every evaluator function a Python generator (which would slow down all
non-generator code) or spawning a thread per generator call that is never started (threads are
lazy, on first resume).
The thread owns only a :class:`_Channel` (the queues plus the function to run), never the generator
object, so an abandoned generator can still be collected: its finaliser nudges ``GeneratorExit``
into the parked body and the thread unwinds.
Divergences from CPython, matching ``docs/limitations/generators.md``: an abandoned generator never
runs its pending ``finally`` blocks once it has been dropped without a close, and
``throw()``/``close()``/``gi_frame`` and friends do not exist.
"""

from __future__ import annotations

import contextlib
import queue
import threading
from typing import Any

from pymonty.rt.exceptions import EXCEPTION_CLASSES, GeneratorExitSignal, MontyExit


class _Channel:
    """The hand-off between a generator's consumer and its body thread."""

    __slots__ = ("args", "from_body", "func", "interp", "kwargs", "to_body")

    def __init__(
        self, interp: Any, func: Any, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> None:
        self.interp = interp
        self.func = func
        self.args = args
        self.kwargs = kwargs
        self.to_body: queue.Queue[Any] = queue.Queue()
        self.from_body: queue.Queue[Any] = queue.Queue()

    # -- called from inside the body's thread -----------------------------------------------------
    def yield_value(self, value: Any) -> Any:
        """Publish ``value`` to the consumer and wait for the next ``send``."""
        self.from_body.put(("yield", value))
        kind, payload = self.to_body.get()
        if kind == "send":
            return payload
        if kind == "close":
            raise GeneratorExitSignal
        raise payload

    def run(self) -> None:
        try:
            result = self.interp.run_generator_body(self)
        except GeneratorExitSignal:
            self._finish(None)
            return
        except MontyExit as exc:
            self._finish(None, exc)
            return
        except BaseException as exc:  # a bug in the evaluator must not die silently
            self._finish(
                None, MontyExit(EXCEPTION_CLASSES["RuntimeError"](f"generator failed: {exc}"))
            )
            return
        self._finish(result)

    def _finish(self, result: Any, error: MontyExit | None = None) -> None:
        with contextlib.suppress(Exception):
            self.from_body.put(
                (
                    "error" if error is not None else "return",
                    error if error is not None else result,
                )
            )


class SandboxGenerator:
    """The value a sandbox generator function returns."""

    __slots__ = ("__weakref__", "_finished", "_running", "_started", "_thread", "channel")

    def __init__(
        self, interp: Any, func: Any, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> None:
        self.channel = _Channel(interp, func, args, kwargs)
        self._thread: threading.Thread | None = None
        self._started = False
        self._finished = False
        self._running = False
        interp.track_generator(self)

    @property
    def interp(self) -> Any:
        return self.channel.interp

    @property
    def func(self) -> Any:
        return self.channel.func

    # -- protocol ---
    def __iter__(self) -> SandboxGenerator:
        return self

    def __next__(self) -> Any:
        try:
            return self.send_value(None)
        except MontyExit as exc:
            if isinstance(exc.value, StopIteration):
                raise StopIteration(exc.value.value) from None
            raise

    def send_value(self, value: Any) -> Any:
        """``send()``: resume the body with ``value`` and return the next yielded value."""
        if self._finished:
            raise MontyExit(EXCEPTION_CLASSES["StopIteration"]())
        if self._running:
            raise MontyExit(EXCEPTION_CLASSES["ValueError"]("generator already executing"))
        self._running = True
        try:
            if not self._started:
                if value is not None:
                    raise MontyExit(
                        EXCEPTION_CLASSES["TypeError"](
                            "can't send non-None value to a just-started generator"
                        )
                    )
                # The body starts on its own; the first resume has nothing to deliver.
                self._start_thread()
            else:
                self.channel.to_body.put(("send", value))
            return self._receive()
        finally:
            self._running = False

    def _start_thread(self) -> None:
        self._started = True
        self._thread = threading.Thread(
            target=self.channel.run, name="pymonty-generator", daemon=True
        )
        self._thread.start()

    def _receive(self) -> Any:
        try:
            kind, payload = self.channel.from_body.get()
        except Exception as exc:  # defensive: never wedge the caller
            self._finished = True
            raise MontyExit(EXCEPTION_CLASSES["RuntimeError"](str(exc))) from None
        if kind == "yield":
            return payload
        self._finished = True
        if kind == "error":
            raise payload
        stop = EXCEPTION_CLASSES["StopIteration"]
        raise MontyExit(stop() if payload is None else stop(payload))

    def close_from_outside(self) -> None:
        if self._finished or not self._started or self._running:
            return
        with contextlib.suppress(Exception):
            self.channel.to_body.put_nowait(("close", None))

    def __del__(self) -> None:
        self.close_from_outside()

    def __repr__(self) -> str:
        return f"<generator object {self.func.name}>"
