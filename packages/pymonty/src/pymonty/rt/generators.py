"""Generators, built on the shared suspension mechanism.

A sandbox generator function runs its body in a dedicated thread that hands control back and forth
through :class:`~pymonty.rt.suspension.Handoff`: ``yield`` parks the body and returns whatever
``send()`` delivered. Suspending a recursive tree-walk mid-expression needs a continuation, and a
parked thread *is* one — without making every evaluator function a Python generator (which would
slow down all non-generator code) or spawning a thread for a generator that is never started
(threads are lazy, on first resume).

The body thread owns only a :class:`_Channel` (the handoff plus the function to run), never the
generator object, so an abandoned generator can still be collected: its finaliser nudges a close
into the parked body and the thread unwinds.

Divergences from CPython, matching ``docs/limitations/generators.md``: an abandoned generator never
runs its pending ``finally`` blocks once it has been dropped without a close, and
``throw()``/``close()``/``gi_frame`` and friends do not exist.
"""

from __future__ import annotations

import contextlib
import threading
from typing import Any

from pymonty.rt.exceptions import EXCEPTION_CLASSES, GeneratorExitSignal, MontyExit
from pymonty.rt.suspension import CLOSE, GENERATOR, Handoff


class _Channel:
    """The parked body side: one handoff and the function to run."""

    __slots__ = ("args", "func", "handoff", "interp", "kwargs")

    def __init__(
        self, interp: Any, func: Any, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> None:
        self.interp = interp
        self.func = func
        self.args = args
        self.kwargs = kwargs
        self.handoff = Handoff()

    # -- called from inside the body's thread -----------------------------------------------------
    def yield_value(self, value: Any) -> Any:
        """Publish ``value`` to the consumer and wait for the next ``send``."""
        self.interp.park(GENERATOR, value)
        reply = self.handoff.park(value)
        if reply is CLOSE:
            raise GeneratorExitSignal
        return reply

    def run(self) -> None:
        try:
            result = self.interp.run_generator_body(self)
        except GeneratorExitSignal:
            self.handoff.finish(None)
            return
        except MontyExit as exc:
            self.handoff.finish(None, exc)
            return
        except BaseException as exc:  # a bug in the evaluator must not die silently
            self.handoff.finish(
                None, MontyExit(EXCEPTION_CLASSES["RuntimeError"](f"generator failed: {exc}"))
            )
            return
        self.handoff.finish(result)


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
                # A body that fell off its end raises `StopIteration()`; one that returned a
                # value carries it, which is what `yield from` reads back.
                value = exc.value.value
                raise (StopIteration() if value is None else StopIteration(value)) from None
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
                self.channel.handoff.resume(value)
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
            event = self.channel.handoff.wait()
        except Exception as exc:  # defensive: never wedge the caller
            self._finished = True
            raise MontyExit(EXCEPTION_CLASSES["RuntimeError"](str(exc))) from None
        if event[0] == "finish":
            _, result, error = event
            self._finished = True
            if error is not None:
                raise error
            stop = EXCEPTION_CLASSES["StopIteration"]
            raise MontyExit(stop() if result is None else stop(result))
        self.interp.resume_suspension()
        return event[1]

    def close_from_outside(self) -> None:
        if self._finished or not self._started or self._running:
            return
        with contextlib.suppress(Exception):
            self.channel.handoff.close()

    def __del__(self) -> None:
        self.close_from_outside()

    def __repr__(self) -> str:
        return f"<generator object {self.func.qualname} at {hex(id(self))}>"
