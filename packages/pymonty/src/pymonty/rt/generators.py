"""Generators.

A sandbox generator function runs its body in a dedicated thread that hands control back and forth
through a pair of queues: ``yield`` parks the body and returns whatever ``send()`` delivered.
Suspending a recursive tree-walk mid-expression needs a continuation, and a hand-off thread *is*
one, without making every evaluator function a Python generator (which would slow down all
non-generator code) or spawning a thread per generator call that is never started (threads are
lazy, on first resume).
Divergences from CPython, matching ``docs/limitations/generators.md``: an abandoned generator never
runs its pending ``finally`` blocks, and ``throw()``/``close()``/``gi_frame`` and friends do not
exist.
"""

from __future__ import annotations

import contextlib
import queue
import threading
from typing import Any

from pymonty.rt.exceptions import EXCEPTION_CLASSES, GeneratorExitSignal, MontyExit

_QUEUE_TIMEOUT = 3600.0


class SandboxGenerator:
    """The value a sandbox generator function returns."""

    __slots__ = (
        "__weakref__",
        "_finished",
        "_from_body",
        "_running",
        "_started",
        "_thread",
        "_to_body",
        "args",
        "func",
        "interp",
        "kwargs",
    )

    def __init__(
        self, interp: Any, func: Any, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> None:
        self.interp = interp
        self.func = func
        self.args = args
        self.kwargs = kwargs
        self._to_body: queue.Queue[Any] = queue.Queue()
        self._from_body: queue.Queue[Any] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._started = False
        self._finished = False
        self._running = False

    # -- protocol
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
                self._to_body.put(("send", value))
            return self._receive()
        finally:
            self._running = False

    def _start_thread(self) -> None:
        self._started = True
        self._thread = threading.Thread(target=self._run, name="pymonty-generator", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            result = self.interp.run_generator_body(self)
        except GeneratorExitSignal:
            self._finish(None)
            return
        except MontyExit as exc:
            self._finish(None, exc)
            return
        except BaseException as exc:
            self._finish(
                None, MontyExit(EXCEPTION_CLASSES["RuntimeError"](f"generator failed: {exc}"))
            )
            return
        self._finish(result)

    def _finish(self, result: Any, error: MontyExit | None = None) -> None:
        self._finished = True
        with contextlib.suppress(Exception):
            self._from_body.put(
                (
                    "error" if error is not None else "return",
                    (error if error is not None else result),
                )
            )

    def _receive(self) -> Any:
        try:
            kind, payload = self._from_body.get()
        except Exception as exc:
            self._finished = True
            raise MontyExit(EXCEPTION_CLASSES["RuntimeError"](str(exc))) from None
        if kind == "yield":
            return payload
        self._finished = True
        if kind == "error":
            raise payload
        stop = EXCEPTION_CLASSES["StopIteration"]
        raise MontyExit(stop() if payload is None else stop(payload))

    # -- called from inside the generator body's thread
    def yield_value(self, value: Any) -> Any:
        """Publish ``value`` to the consumer and wait for the next ``send``."""
        self._from_body.put(("yield", value))
        kind, payload = self._to_body.get()
        if kind == "send":
            return payload
        if kind == "close":
            raise GeneratorExitSignal
        raise payload

    def close_from_outside(self) -> None:
        if self._finished or not self._started or self._running:
            return
        with contextlib.suppress(Exception):
            self._to_body.put_nowait(("close", None))

    def __del__(self) -> None:
        self.close_from_outside()

    def __repr__(self) -> str:
        return f"<generator object {self.func.name}>"
