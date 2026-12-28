"""Background workers for the ctx.term application runtime."""

from __future__ import annotations

import asyncio
import inspect
import threading
from collections.abc import Callable
from typing import Any

from .events import Message

__all__ = ["Worker", "WorkerCancelled", "WorkerDone", "WorkerFailed"]


class WorkerDone(Message):
    def __init__(self, worker: Worker, result: Any) -> None:
        super().__init__(control=worker)
        self.worker = worker
        self.result = result


class WorkerFailed(Message):
    def __init__(self, worker: Worker, error: BaseException) -> None:
        super().__init__(control=worker)
        self.worker = worker
        self.error = error


class WorkerCancelled(Message):
    def __init__(self, worker: Worker) -> None:
        super().__init__(control=worker)
        self.worker = worker


class Worker:
    """Run one callable on a background daemon thread."""

    def __init__(
        self,
        app: Any,
        work: Callable[[], Any],
        *,
        name: str | None = None,
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[BaseException], None] | None = None,
    ) -> None:
        self.app = app
        self.work = work
        self.name = name or getattr(work, "__name__", "worker")
        self.on_done = on_done
        self.on_error = on_error
        self.result: Any = None
        self.error: BaseException | None = None
        self.done = False
        self.cancelled = False
        self._cancel = threading.Event()
        self._thread = threading.Thread(target=self._run, name=self.name, daemon=True)

    @property
    def active(self) -> bool:
        return not self.done and not self.cancelled

    def start(self) -> Worker:
        self._thread.start()
        return self

    def join(self, timeout: float | None = None) -> Any:
        self._thread.join(timeout)
        return self.result

    def cancel(self) -> None:
        if self.done or self.cancelled:
            return
        self.cancelled = True
        self._cancel.set()
        self.done = True
        self.app._worker_finished(self)

    def _run(self) -> None:
        if self._cancel.is_set():
            return
        try:
            value = self.work()
            if inspect.isawaitable(value):
                value = asyncio.run(value)
        except Exception as exc:  # noqa: BLE001 - worker boundary captures failures
            if self._cancel.is_set():
                return
            self.error = exc
            self.done = True
            self.app._worker_finished(self)
            return
        if self._cancel.is_set():
            return
        self.result = value
        self.done = True
        self.app._worker_finished(self)
