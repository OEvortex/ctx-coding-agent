"""``asyncio``, ``async def`` and ``await``: the sandbox's own cooperative scheduler.

Monty has no event loop object and no preemption: the host is the loop, and a coroutine suspends
only where the language says so. This module reproduces that shape. A spawned task (an
``asyncio.create_task`` handle, or one child of a ``gather``/``wait``) runs on its own hand-off
thread — the trick :mod:`pymonty.rt.generators` uses to suspend a recursive tree-walk — and the
session's :class:`Loop` passes a single *token* between them, so exactly one task executes at a
time and the sandbox's shared state stays as single-threaded as Monty's bytecode VM.

Awaiting follows Monty's scheduler rather than CPython's:

* an awaitable that is already settled gives the ready tasks one turn and then continues, and does
  so *eagerly* when nothing else can run (``yield_to_ready_tasks``);
* a task that has to wait blocks, and the token goes to the next ready task;
* ``asyncio.sleep`` and a ``wait`` timeout start their clock at the *call*, because the reference's
  host answers sleeps inline: the time is already behind us when they are awaited.

Every awaitable here is a sandbox value. No host coroutine, future or event loop reaches a
snippet, and the only host calls are ``time.sleep`` (a kernel, like ``times.py``'s) and the
external-function boundary phase P3 already owns. The divergences implemented here are the ones
``docs/limitations/asyncio.md`` and ``docs/limitations/generators.md`` record: coroutines are
single-shot, tasks are never cancelled, a pending host future has one awaiter, and a discarded
``gather`` runs nothing. Async generator functions stay refused at parse time because the reference
has none.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import inspect
import threading
import time
from typing import Any

from pymonty.rt import ops
from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from pymonty.rt.formatting import repr_of, str_of

FIRST_COMPLETED = "FIRST_COMPLETED"
FIRST_EXCEPTION = "FIRST_EXCEPTION"
ALL_COMPLETED = "ALL_COMPLETED"

#: The turns an awaiting ``wait`` gives ready tasks first: CPython's task spends one on its
#: callbacks and one on its wake-up, which is the reference's ``WAIT_TURNS``.
WAIT_TURNS = 2

#: The longest real wait, matching ``times.py``'s cap on ``time.sleep``.
_SLEEP_MAX = 10.0

#: How long a task waits on a turn that nothing can hand it before the port reports the stall.
#: Only scheduling jitter is worth waiting for: with no ready task and no outstanding host
#: future the session can never progress again, and the reference reports that stall at once
#: (``pending_futures_exit``).
_IDLE_GRACE = 0.2

_NEW = "new"
_RUNNING = "running"
_COMPLETED = "completed"
_PENDING = "pending"
_FAILED = "failed"

_READY = "ready"
_BLOCKED = "blocked"
_WAITING = "waiting"
_DONE = "done"


class _InvalidStateError(Exception):
    """``asyncio.InvalidStateError``: ``result()``/``exception()`` before the task settles."""


class _Unset:
    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "<unset>"


_UNSET = _Unset()


def _runtime(message: str) -> MontyExit:
    return MontyExit(EXCEPTION_CLASSES["RuntimeError"](message))


def _not_implemented(message: str) -> MontyExit:
    return MontyExit(EXCEPTION_CLASSES["NotImplementedError"](message))


def _type_error(message: str) -> MontyExit:
    return MontyExit(EXCEPTION_CLASSES["TypeError"](message))


def _copy_error(error: MontyExit) -> MontyExit:
    """A fresh exception object for one ``Task.exception()`` read, as Monty documents."""
    value = error.value
    with contextlib.suppress(Exception):
        value = type(value)(*value.args)
    return MontyExit(value, list(error.entries))


# -- the scheduler ---------------------------------------------------------------------------


class _Job:
    """One unit of concurrent execution: the module body, a task, or a gather child."""

    __slots__ = (
        "_turn",
        "_turn_held",
        "closed",
        "error",
        "loop",
        "name",
        "observers",
        "result",
        "runner",
        "state",
        "thread",
        "waiting",
    )

    def __init__(self, loop: Loop, runner: Any, name: str) -> None:
        self.loop = loop
        self.runner = runner
        self.name = name
        self.state = _READY
        self._turn = threading.Condition()
        self._turn_held = False
        self.closed = False
        self.waiting = False
        self.thread: threading.Thread | None = None
        self.result: Any = None
        self.error: MontyExit | None = None
        #: Awaitables whose completion wakes this job (a task handle, a gather, a wait).
        self.observers: list[Any] = []

    @property
    def done(self) -> bool:
        return self.state is _DONE

    @property
    def turn(self) -> bool:
        return self._turn_held

    @turn.setter
    def turn(self, value: bool) -> None:
        self._turn_held = value

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, name=f"pymonty-{self.name}", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        self.loop._local.job = self
        try:
            # A fresh job owns no token: it starts only when the scheduler hands it one.
            self.wait_turn()
            self.result = self.runner()
        except MontyExit as exc:
            self.error = exc
        except BaseException as exc:  # a bug in the evaluator must not die silently
            self.error = MontyExit(
                EXCEPTION_CLASSES["RuntimeError"](f"asyncio task failed: {exc}")
            )
        self.loop.finish(self)

    def wake(self) -> None:
        """An awaited value this job is waiting for settled: queue it for its next turn."""
        self.loop.wake(self)

    def wait_turn(self) -> None:
        """Block until the scheduler passes this job the token.

        Passing the turn is a flag rather than a queued message, so a second hand-off aimed at a
        job that has not been scheduled yet cannot leave a stray token behind for it to spend. The
        loop keeps the list of jobs parked here, so a job that finishes when nothing else is ready
        knows who to hand the token to.
        """
        self.loop.park_turn(self)
        try:
            with self._turn:
                while not self.turn and not self.closed:
                    self._turn.wait()
                self.turn = False
        finally:
            self.loop.unpark_turn(self)
        if self.closed:
            raise _runtime("the session was closed while a task was suspended")

    def hand_off(self) -> None:
        """Give this job the token."""
        with self._turn:
            self.turn = True
            self._turn.notify()


class Loop:
    """One session's cooperative scheduler: a ready queue plus the job holding the token.

    ``current`` names the job whose thread is running. Every switch hands the token to exactly one
    job, which is what keeps the sandbox free of races even though tasks are threads. A job that
    cannot proceed hands the token on and waits for work; the job that cleaned up last hands the
    token back to the job waiting on it, so no turn is ever lost.
    """

    __slots__ = (
        "_local",
        "_waiting",
        "_work",
        "closed",
        "current",
        "futures",
        "interp",
        "jobs",
        "next_call_id",
        "next_task_name",
        "ready",
    )

    def __init__(self, interp: Any) -> None:
        self.interp = interp
        self.ready: collections.deque[_Job] = collections.deque()
        self.current: _Job | None = None
        self.futures: dict[int, Future] = {}
        self.jobs: list[_Job] = []
        self.next_call_id = 0
        self.next_task_name = 2
        self.closed = False
        self._local = threading.local()
        self._work = threading.Condition()
        self._waiting: list[_Job] = []

    # -- the job this thread runs -----------------------------------------------------------
    @property
    def job(self) -> _Job | None:
        return getattr(self._local, "job", None)

    def enter(self) -> _Job:
        """The job for this thread, minting the root job on the first async operation."""
        job = self.job
        if job is None:
            job = _Job(self, None, "main")
            job.state = _RUNNING
            self._local.job = job
            self.current = job
            self.jobs.append(job)
        return job

    def spawn(self, runner: Any, name: str = "task") -> _Job:
        job = _Job(self, runner, name)
        self.jobs.append(job)
        self.push(job)
        job.start()
        return job

    def allocate_call_id(self) -> int:
        self.next_call_id += 1
        return self.next_call_id

    def allocate_task_name(self) -> str:
        name = f"Task-{self.next_task_name}"
        self.next_task_name += 1
        return name

    # -- the ready queue --------------------------------------------------------------------
    def push(self, job: _Job) -> None:
        """Queue a runnable job and wake anybody idling for work.

        The queue is the scheduling hint, not the job's ``state``: a queued job that is asleep in
        ``wait_turn`` is simply handed its turn when it comes up, and a duplicate entry costs
        nothing because a turn is a flag.
        """
        job.state = _READY
        with self._work:
            self.ready.append(job)
            self._work.notify_all()

    def take_ready(self, me: _Job | None = None) -> _Job | None:
        """The next job to run, skipping the one asking and any job that has finished."""
        with self._work:
            while self.ready:
                job = self.ready.popleft()
                if job is me or job.state is _DONE or job.closed:
                    continue
                return job
        return None

    def park_turn(self, job: _Job) -> None:
        """Record that ``job`` has handed the token on and is waiting for it back."""
        with self._work:
            job.waiting = True
            self._waiting.append(job)

    def unpark_turn(self, job: _Job) -> None:
        with self._work:
            job.waiting = False
            if job in self._waiting:
                self._waiting.remove(job)

    def next_waiter(self, me: _Job) -> _Job | None:
        """A job parked for its turn, most recent first: where a finished job sends the token."""
        with self._work:
            for job in reversed(self._waiting):
                if job is not me and job.waiting and job.state is not _DONE and not job.closed:
                    return job
        return None

    def wake(self, job: _Job) -> None:
        """A job's awaitable settled: queue it, and let idling jobs re-read their own condition."""
        if job.state is not _DONE and job.state is not _RUNNING:
            self.push(job)
        else:
            with self._work:
                self._work.notify_all()

    # -- switching --------------------------------------------------------------------------
    def switch_to(self, nxt: _Job) -> None:
        """Hand the token to ``nxt`` and block until it comes back."""
        me = self.current
        assert me is not None
        nxt.state = _RUNNING
        self.current = nxt
        me.state = _BLOCKED
        nxt.hand_off()
        me.wait_turn()
        self.current = me
        me.state = _RUNNING

    def hand_back(self, job: _Job) -> None:
        """Give the token back to the job that handed it over, so its turn is not lost."""
        job.state = _RUNNING
        self.current = job
        job.hand_off()

    def yield_to_ready(self) -> None:
        """Give the ready tasks one turn, then carry on where this job stopped."""
        me = self.enter()
        nxt = self.take_ready(me)
        if nxt is None:
            return
        self.push(me)
        self.switch_to(nxt)

    def block(self, settled: Any) -> None:
        """Run other tasks until ``settled()`` holds."""
        me = self.enter()
        while not settled():
            if me.closed or self.closed:
                raise _runtime("the session was closed while a task was suspended")
            nxt = self.take_ready(me)
            if nxt is not None:
                self.switch_to(nxt)
                continue
            if self.pump():
                continue
            self.idle(me, settled)
        me.state = _RUNNING

    def idle(self, me: _Job, settled: Any) -> None:
        """Wait for another task to become runnable, or report that nothing can progress."""
        waited = 0.0
        while not settled():
            if me.closed or self.closed:
                raise _runtime("the session was closed while a task was suspended")
            with self._work:
                if self.ready:
                    return
                busy = self.current is not None and self.current is not me
                woken = self._work.wait(0.05)
            if woken or busy:
                waited = 0.0
                continue
            waited += 0.05
            if waited > _IDLE_GRACE:
                raise _runtime("asyncio: no task can make progress")

    def finish(self, job: _Job) -> None:
        """Retire one job: wake what waited on it, then pass the token on."""
        self.current = job
        job.state = _DONE
        observers, job.observers = job.observers, []
        for observer in observers:
            observer.wake()
        nxt = self.take_ready(job)
        if nxt is not None:
            self.current = nxt
            nxt.state = _RUNNING
            nxt.hand_off()
            return
        handed = self.next_waiter(job)
        if handed is not None:
            self.hand_back(handed)
            return
        with self._work:
            self._work.notify_all()

    # -- the host boundary ------------------------------------------------------------------
    def pump(self) -> bool:
        """Hand every unresolved host future to the host; ``False`` when nothing is waiting."""
        pending = [future for future in self.futures.values() if future.state is _PENDING]
        if not pending:
            return False
        driver = getattr(self.interp, "park_on_host", None)
        if driver is None:
            for future in pending:
                future.settle()
        else:
            driver.park_futures(pending)
        return True

    def close(self) -> None:
        self.closed = True
        for job in self.jobs:
            if job.state is not _DONE:
                job.closed = True
                job.hand_off()
        with self._work:
            self.ready.clear()
            self._work.notify_all()
        self.jobs.clear()


def loop_for(interp: Any) -> Loop:
    """This session's scheduler, created on the first async operation."""
    loop = getattr(interp, "async_loop", None)
    if loop is None:
        loop = Loop(interp)
        interp.async_loop = loop
    return loop


def close_loop(interp: Any) -> None:
    """Unpark every task of a session that is going away."""
    loop = getattr(interp, "async_loop", None)
    if loop is not None:
        loop.close()


# -- awaitable values ------------------------------------------------------------------------


class _Awaitable:
    """Shared bookkeeping: who must be woken when this settles."""

    __slots__ = ("observers",)

    def __init__(self) -> None:
        self.observers: list[Any] = []

    def notify(self) -> None:
        observers, self.observers = self.observers, []
        for observer in observers:
            observer.wake()

    def wake(self) -> None:
        """A wait observes other awaitables; it has no state a completion can advance."""


class Coroutine(_Awaitable):
    """The single-shot result of calling an ``async def`` function.

    Arguments bind at the call, as Monty's coroutine namespace does, so a bad call raises where
    CPython raises it. Awaiting runs the body on the awaiting task's stack: ``await`` of a
    coroutine is an ordinary nested call, and only tasks get a thread of their own.
    """

    __slots__ = ("frame", "function", "interp", "job", "state")

    def __init__(
        self, interp: Any, function: Any, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> None:
        super().__init__()
        self.interp = interp
        self.function = function
        self.state = _NEW
        self.job: _Job | None = None
        self.frame = interp.function_frame(function, args)
        interp.bind_arguments(function, args, kwargs, self.frame)

    def await_on(self, interp: Any, caller: Any) -> Any:
        return self.run(caller)

    def run(self, caller: Any) -> Any:
        if self.state is not _NEW:
            raise _runtime("cannot reuse already awaited coroutine")
        self.state = _RUNNING
        interp = self.interp
        interp.depth += 1
        try:
            if interp.depth > interp.max_depth:
                raise MontyExit(
                    EXCEPTION_CLASSES["RecursionError"]("maximum recursion depth exceeded"),
                    [caller.entry()] if caller is not None else [],
                )
            value = interp.run_coroutine_body(self)
        except MontyExit as exc:
            if caller is not None:
                exc.add_entry(caller.entry())
            raise
        finally:
            interp.depth -= 1
            self.state = _COMPLETED
        return value

    #: A coroutine is unhashable, as CPython's is: ``hash(asyncio.sleep(0))`` refuses.
    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f"<coroutine object {self.function.name} at {hex(id(self))}>"


class Sleep(_Awaitable):
    """``asyncio.sleep``: the wait happened at the call, so the await only yields the loop."""

    __slots__ = ("result",)

    def __init__(self, result: Any) -> None:
        super().__init__()
        self.result = result

    def await_on(self, interp: Any, caller: Any) -> Any:
        del caller
        loop_for(interp).yield_to_ready()
        return self.result

    def done(self) -> bool:
        return True

    def __repr__(self) -> str:
        return "<coroutine external_future(1)>"


class Future(_Awaitable):
    """A host-driven external future: the reference's ``ExternalFuture``.

    A host thunk produces the value the first time anybody needs it, so a future still pending
    refuses a second awaiter and, once settled, replays its cached value or error to every later
    await — including a failed one, which re-raises rather than re-running anything.
    """

    __slots__ = ("awaiter", "call_id", "error", "result", "state", "thunk")

    def __init__(
        self, thunk: Any = None, value: Any = _UNSET, error: BaseException | None = None
    ) -> None:
        super().__init__()
        self.thunk = thunk
        self.result = None if value is _UNSET else value
        self.error = error
        self.awaiter: _Job | None = None
        self.call_id = 0
        if error is not None:
            self.state = _FAILED
        elif value is _UNSET and thunk is not None:
            self.state = _PENDING
        else:
            self.state = _COMPLETED

    @classmethod
    def pending(cls, call_id: int = 0) -> Future:
        """A future with no thunk yet: what a dump replay rebuilds from its journal."""
        future = cls()
        future.state = _PENDING
        future.call_id = call_id
        return future

    # -- host side
    def settle(self) -> None:
        """Ask the host for this future's outcome, once."""
        if self.state is not _PENDING or self.thunk is None:
            return
        try:
            self.result = self.thunk()
        except BaseException as exc:  # the host's own failure crosses as an exception
            self.error = exc
            self.state = _FAILED
        else:
            self.state = _COMPLETED
        self.notify()

    def resolve(self, value: Any) -> None:
        self.result = value
        self.error = None
        self.state = _COMPLETED
        self.notify()

    def fail(self, error: BaseException) -> None:
        self.result = None
        self.error = error
        self.state = _FAILED
        self.notify()

    # -- sandbox side
    def done(self) -> bool:
        return self.state is not _PENDING

    def register(self, loop: Loop) -> None:
        """Make this future one the host is asked about when every task is blocked."""
        if self.state is not _PENDING:
            return
        if not self.call_id:
            self.call_id = loop.allocate_call_id()
        loop.futures[self.call_id] = self

    def unregister(self, loop: Loop) -> None:
        if self.call_id:
            loop.futures.pop(self.call_id, None)

    def await_on(self, interp: Any, caller: Any) -> Any:
        if self.state is _PENDING:
            loop = loop_for(interp)
            job = loop.enter()
            if self.awaiter is not None and self.awaiter is not job:
                raise _runtime("cannot reuse already awaited future")
            self.awaiter = job
            self.register(loop)
            self.observers.append(job)
            try:
                loop.block(lambda: self.state is not _PENDING)
            finally:
                self.awaiter = None
                self.unregister(loop)
        if self.state is _FAILED and self.error is not None:
            raise MontyExit(self.error, [caller.entry()] if caller is not None else [])
        return self.result

    def __repr__(self) -> str:
        return "<coroutine external_future(0)>"


class Task(_Awaitable):
    """``asyncio.Task``: the Python-visible handle on a spawned coroutine or adopted awaitable."""

    __slots__ = ("coro", "error", "item", "job", "loop", "name", "state", "value")

    def __init__(self, loop: Loop, item: Any, name: str | None = None) -> None:
        super().__init__()
        self.loop = loop
        self.item = item
        self.name = loop.allocate_task_name() if name is None else name
        self.state = _PENDING
        self.value: Any = None
        self.error: MontyExit | None = None
        self.job: _Job | None = None
        self.coro = item if isinstance(item, Coroutine) else None

    # -- the scheduler drives this
    def start(self) -> None:
        item = self.item
        if isinstance(item, Coroutine) and (item.state is not _NEW or item.job is not None):
            self.settle_failure(_runtime("cannot reuse already awaited coroutine"))
            return
        self.job = self.loop.spawn(self._runner, name="task")
        self.job.observers.append(self)

    def _runner(self) -> Any:
        try:
            value = await_value(self.loop.interp, self.item, None)
        except MontyExit as exc:
            self.settle_failure(exc)
            raise
        self.settle_success(value)
        return value

    def settle_success(self, value: Any) -> None:
        if self.state is _PENDING:
            self.state = _COMPLETED
            self.value = value
            self.notify()

    def settle_failure(self, error: MontyExit) -> None:
        if self.state is _PENDING:
            self.state = _FAILED
            self.error = error
            self.notify()

    def wake(self) -> None:
        if self.state is not _PENDING:
            self.notify()

    # -- the sandbox-visible surface
    def await_on(self, interp: Any, caller: Any) -> Any:
        if self.state is _PENDING:
            loop = loop_for(interp)
            job = loop.enter()
            if self.job is job:
                raise _runtime(f"Task cannot await on itself: {self!r}")
            self.observers.append(job)
            loop.block(lambda: self.state is not _PENDING)
        if self.state is _FAILED:
            raise self._replay(caller)
        return self.value

    def _replay(self, caller: Any) -> MontyExit:
        error = self.error
        assert error is not None
        if caller is not None:
            error.add_entry(caller.entry())
        return error

    def done(self) -> bool:
        return self.state is not _PENDING

    def cancelled(self) -> bool:
        return False

    def cancel(self, *args: Any) -> bool:
        del args
        if self.done():
            return False
        raise _not_implemented(
            "Task.cancel() is not implemented: Monty does not support cancelling tasks"
        )

    def result(self) -> Any:
        if self.state is _PENDING:
            raise MontyExit(_InvalidStateError("Result is not set."))
        if self.state is _FAILED:
            raise self._replay(None)
        return self.value

    def exception(self) -> Any:
        if self.state is _PENDING:
            raise MontyExit(_InvalidStateError("Exception is not set."))
        if self.state is _FAILED and self.error is not None:
            return _copy_error(self.error).value
        return None

    def get_name(self) -> str:
        return self.name

    def set_name(self, value: Any) -> None:
        self.name = str_of(self.loop.interp, value)

    def get_coro(self) -> Any:
        return self.item

    def __repr__(self) -> str:
        state = "pending" if self.state is _PENDING else "finished"
        return f"<Task {state} name={self.name!r}>"


class Gather(_Awaitable):
    """``asyncio.gather``: spawn the children on the first await, then collect them in order."""

    __slots__ = (
        "awaiter",
        "error",
        "interp",
        "items",
        "outstanding",
        "result",
        "results",
        "slots",
        "state",
    )

    def __init__(self, interp: Any, items: list[Any]) -> None:
        super().__init__()
        self.interp = interp
        self.items = items
        self.state = _PENDING
        self.result: list[Any] = []
        self.error: MontyExit | None = None
        self.awaiter: _Job | None = None
        self.results: list[Any] = []
        self.slots: dict[int, list[int]] = {}
        self.outstanding = 0

    def await_on(self, interp: Any, caller: Any) -> Any:
        del caller
        loop = loop_for(interp)
        if self.state is _PENDING:
            self.commit(loop)
        if self.state is _PENDING:
            job = loop.enter()
            if self.awaiter is not None and self.awaiter is not job:
                raise _runtime("cannot reuse already awaited coroutine")
            self.awaiter = job
            self.observers.append(job)
            try:
                loop.block(lambda: self.state is not _PENDING)
            finally:
                self.awaiter = None
        if self.state is _FAILED and self.error is not None:
            raise self.error
        return self.result

    def commit(self, loop: Loop) -> None:
        """Spawn one task per distinct awaitable, in argument order."""
        self.results = [_UNSET] * len(self.items)
        for index, item in enumerate(self.items):
            slots = self.slots.get(id(item))
            if slots is not None:
                slots.append(index)
                continue
            self.slots[id(item)] = [index]
            try:
                runner = self._runner_for(item)
            except MontyExit as exc:
                self.state = _FAILED
                self.error = exc
                return
            self.outstanding += 1
            job = loop.spawn(runner, name="gather")
            if isinstance(item, Coroutine):
                item.job = job
            job.observers.append(self)
        if self.outstanding == 0:
            self.state = _COMPLETED
            self.result = []

    def _runner_for(self, item: Any) -> Any:
        interp = self.interp
        if isinstance(item, Coroutine):
            if item.state is not _NEW or item.job is not None:
                raise _runtime("cannot reuse already awaited coroutine")
        elif not isinstance(item, (Task, Gather, Wait, Future, Sleep)):
            raise _type_error("An asyncio.Future, a coroutine or an awaitable is required")

        def run() -> Any:
            try:
                value = await_value(interp, item, None)
            except MontyExit as exc:
                self._settle(item, None, exc)
                return None
            self._settle(item, value, None)
            return value

        return run

    def _settle(self, item: Any, value: Any, error: MontyExit | None) -> None:
        self.outstanding -= 1
        if error is not None:
            if self.error is None:
                self.error = error
                self.state = _FAILED
                self.notify()
            return
        for index in self.slots[id(item)]:
            self.results[index] = value
        if self.outstanding == 0 and self.error is None:
            self.state = _COMPLETED
            self.result = list(self.results)
            self.notify()

    def wake(self) -> None:
        if self.state is not _PENDING:
            self.notify()

    def __repr__(self) -> str:
        return f"<coroutine object gather at {hex(id(self))}>"


class Wait(_Awaitable):
    """``asyncio.wait``: a single-use future over tasks and host futures with an early timer."""

    __slots__ = (
        "awaiter",
        "done_list",
        "fs",
        "inputs",
        "pending_inputs",
        "return_when",
        "state",
        "timed_out",
        "timeout",
        "turns",
    )

    def __init__(self, interp: Any, fs: Any, timeout: Any, return_when: Any) -> None:
        super().__init__()
        self.fs = fs
        self.timeout = timeout
        self.return_when = ALL_COMPLETED if return_when is _UNSET else return_when
        self.state = _NEW
        self.timed_out = False
        self.inputs: list[Any] = []
        self.pending_inputs: list[Any] = []
        self.done_list: list[Any] = []
        self.turns = 0
        self.awaiter: _Job | None = None
        self._start_timer(interp)

    def _start_timer(self, interp: Any) -> None:
        """The timer starts at the call: the reference's host has already slept it off here."""
        timeout = self.timeout
        if timeout is None:
            return
        try:
            end = 0.0 + timeout
        except MontyExit:
            raise
        except TypeError:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"unsupported operand type(s) for +: 'float' and '{interp.type_name(timeout)}'"
                )
            ) from None
        if end != end or end <= 0:
            self.timed_out = True
            return
        delay = min(end, _SLEEP_MAX)
        resources = getattr(interp, "resources", None)
        if resources is not None:
            resources.sandbox_sleep(delay)
        if delay:
            time.sleep(delay)
        self.timed_out = True

    def await_on(self, interp: Any, caller: Any) -> Any:
        del caller
        loop = loop_for(interp)
        job = loop.enter()
        if self.state is _COMPLETED:
            raise _runtime("cannot reuse already awaited coroutine")
        if self.state is _NEW:
            self._commit(interp)
            self.state = _RUNNING
            self.awaiter = job
        elif self.awaiter is not job:
            raise _runtime("coroutine is being awaited already")
        while self.turns < WAIT_TURNS:
            self.turns += 1
            loop.yield_to_ready()
        if not self._settled():
            self.observers.append(job)
            for item in self.pending_inputs:
                if isinstance(item, Future):
                    item.register(loop)
            try:
                loop.block(self._settled)
            finally:
                for item in self.inputs:
                    if isinstance(item, Future):
                        item.unregister(loop)
        self.state = _COMPLETED
        return self._result()

    def _commit(self, interp: Any) -> None:
        """Materialise ``fs`` in CPython's order: ``return_when`` first, then the elements."""
        condition = self.return_when
        if condition not in (FIRST_COMPLETED, FIRST_EXCEPTION, ALL_COMPLETED):
            raise MontyExit(
                EXCEPTION_CLASSES["ValueError"](f"Invalid return_when value: {_text(condition)}")
            )
        if isinstance(self.fs, (Task, Future, Coroutine, Wait, Gather, Sleep)):
            raise _type_error(f"expect a list of futures, not {_label(interp, self.fs)}")
        if not ops.truth(interp, self.fs):
            raise MontyExit(EXCEPTION_CLASSES["ValueError"]("Set of Tasks/Futures is empty."))
        elements = list(interp.iterate(self.fs))
        if any(isinstance(item, Coroutine | Wait | Gather) for item in elements):
            raise _type_error("Passing coroutines is forbidden, use tasks explicitly.")
        seen: set[int] = set()
        inputs: list[Any] = []
        for item in elements:
            if not isinstance(item, (Task, Future)):
                raise MontyExit(
                    EXCEPTION_CLASSES["AttributeError"](
                        f"'{_label(interp, item)}' object has no attribute 'add_done_callback'"
                    )
                )
            if id(item) in seen:
                continue
            seen.add(id(item))
            inputs.append(item)
        if not inputs:
            raise MontyExit(EXCEPTION_CLASSES["ValueError"]("Set of Tasks/Futures is empty."))
        self.inputs = inputs

    def _settled(self) -> bool:
        """Whether ``return_when`` holds, refreshing the done/pending split on the way."""
        if self.state is _COMPLETED:
            return True
        done: list[Any] = []
        pending: list[Any] = []
        failed = False
        for item in self.inputs:
            if item.done():
                done.append(item)
                if isinstance(item, (Task, Future)) and item.state is _FAILED:
                    failed = True
            else:
                pending.append(item)
        self.done_list = done
        self.pending_inputs = pending
        if self.timed_out:
            return True
        if self.return_when == ALL_COMPLETED:
            return not pending
        if self.return_when == FIRST_COMPLETED:
            return bool(done)
        return failed or not pending

    def _result(self) -> tuple[set, set]:
        return set(self.done_list), set(self.pending_inputs)

    #: ``wait`` returns a coroutine in Monty, so it is unhashable like one.
    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f"<coroutine object wait at {hex(id(self))}>"


def _text(value: Any) -> str:
    return value if isinstance(value, str) else str(value)


def _label(interp: Any, value: Any) -> str:
    """The type name CPython spells in a ``wait`` error: bare, without a display module."""
    if isinstance(value, Task):
        return "Task"
    if isinstance(value, Future):
        return "Future"
    if isinstance(value, (Coroutine, Wait, Gather, Sleep)):
        return "coroutine"
    if value is None:
        return "NoneType"
    return interp.type_name(value)


def is_awaitable(value: Any) -> bool:
    """Whether a host handed the sandbox something ``await`` accepts (a coroutine or future)."""
    return isinstance(value, (Coroutine, Task, Gather, Wait, Future, Sleep))


def host_future(value: Any) -> Any:
    """A host async function's result as the awaitable the sandbox sees.

    A host ``async def`` returns a coroutine, which crosses as the external future the scheduler
    waits on: the reference's host answers with its own future, and this port resolves it where the
    inline host does. Suspending inside one is the one shape a sync host cannot drive.
    """
    if is_awaitable(value):
        return value
    if inspect.iscoroutine(value):
        return Future(lambda: _drive_host_coroutine(value))
    if isinstance(value, asyncio.Future):
        # The reference's host hands back its own ``asyncio.Future`` for an async external call
        # (``scripts/test_fixtures.py``), so one that is already settled crosses as a settled
        # sandbox future and a pending one is read when the scheduler polls it.
        if value.done() and value.exception() is None:
            return Future(None, value.result())
        return Future(lambda: _read_host_future(value))
    return None


def _read_host_future(future: Any) -> Any:
    """One host future's outcome, as the value a sandbox future resolves to or raises."""
    error = future.exception()
    if error is not None:
        raise error
    return future.result()


def _drive_host_coroutine(coroutine: Any) -> Any:
    try:
        coroutine.send(None)
    except StopIteration as stop:
        return stop.value
    raise MontyExit(
        EXCEPTION_CLASSES["NotImplementedError"](
            "a host coroutine that suspends cannot be awaited by pymonty"
        )
    )


def await_value(interp: Any, value: Any, frame: Any) -> Any:
    """``await value``: run an awaitable, or refuse it with CPython's wording.

    A failure raised across the await chains onto the exception the snippet is handling, as any
    raise inside an ``except`` block does: ``async/task.md``'s "awaiting a failed task chains the
    caller's handled exception" case pins it.
    """
    if isinstance(value, (Coroutine, Task, Gather, Wait, Future, Sleep)):
        try:
            return value.await_on(interp, frame)
        except MontyExit as exc:
            current = None if frame is None else frame.current_exc
            if (
                current is not None
                and exc.value is not current.value
                and exc.value.__context__ is None
            ):
                exc.value.__context__ = current.value
            raise
    raise MontyExit(
        EXCEPTION_CLASSES["TypeError"](f"'{interp.type_name(value)}' object can't be awaited"),
        [frame.entry()] if frame is not None else [],
    )


# -- the module's functions ------------------------------------------------------------------


def _no_kwargs(name: str, kwargs: dict[str, Any]) -> None:
    if kwargs:
        raise _type_error(f"{name}() got an unexpected keyword argument {next(iter(kwargs))!r}")


def _run(interp: Any, *args: Any, **kwargs: Any) -> Any:
    _no_kwargs("run", kwargs)
    if not args:
        raise _type_error("run() missing 1 required positional argument: 'main'")
    if len(args) > 1:
        raise _type_error(f"run() takes 1 positional argument but {len(args)} were given")
    main = args[0]
    if not isinstance(main, (Coroutine, Task, Gather, Wait, Future, Sleep)):
        raise _type_error("a coroutine was expected, got " + repr_of(interp, main))
    loop = loop_for(interp)
    job = loop.spawn(lambda: await_value(interp, main, None), name="run")
    loop.block(lambda: job.done)
    if job.error is not None:
        raise job.error
    return job.result


def _create_task(interp: Any, *args: Any, **kwargs: Any) -> Any:
    name = kwargs.pop("name", None)
    if kwargs:
        raise _type_error(
            f"create_task() got an unexpected keyword argument {next(iter(kwargs))!r}"
        )
    if not args:
        raise _type_error("create_task() missing 1 required positional argument: 'coro'")
    if len(args) > 1:
        raise _type_error(f"create_task() takes 1 positional argument but {len(args)} were given")
    item = args[0]
    if not isinstance(item, (Coroutine, Gather, Wait, Future, Sleep)):
        raise _type_error("a coroutine was expected, got " + repr_of(interp, item))
    loop = loop_for(interp)
    label = None if name is None else str_of(interp, name)
    task = Task(loop, item, label)
    task.start()
    return task


def _gather(interp: Any, *args: Any, **kwargs: Any) -> Any:
    if kwargs:
        raise _not_implemented("gather() does not yet support keyword arguments")
    return Gather(interp, list(args))


def _wait(interp: Any, *args: Any, **kwargs: Any) -> Any:
    timeout = kwargs.pop("timeout", None)
    return_when = kwargs.pop("return_when", _UNSET)
    if kwargs:
        raise _type_error(f"wait() got an unexpected keyword argument {next(iter(kwargs))!r}")
    if not args:
        raise _type_error("wait() missing 1 required positional argument: 'fs'")
    if len(args) > 1:
        raise _type_error(f"wait() takes 1 positional argument but {len(args)} were given")
    return Wait(interp, args[0], timeout, return_when)


def _sleep(interp: Any, *args: Any, **kwargs: Any) -> Any:
    result = kwargs.pop("result", None)
    if kwargs:
        raise _type_error(f"sleep() got an unexpected keyword argument {next(iter(kwargs))!r}")
    if not args:
        raise _type_error("sleep() missing 1 required positional argument: 'delay'")
    if len(args) > 2:
        raise _type_error(
            f"sleep() takes from 1 to 2 positional arguments but {len(args)} were given"
        )
    delay = args[0]
    if len(args) == 2:
        result = args[1]
    elapsed = _sleep_delay(interp, delay)
    resources = getattr(interp, "resources", None)
    if resources is not None:
        resources.sandbox_sleep(elapsed)
    if elapsed:
        time.sleep(elapsed)
    return Sleep(result)


def _sleep_delay(interp: Any, delay: Any) -> float:
    """The delay ``asyncio.sleep`` really waits: CPython's ``delay <= 0``, NaN, then the cap."""
    try:
        non_positive = delay <= 0
    except MontyExit:
        raise
    except TypeError:
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                f"'<=' not supported between instances of '{interp.type_name(delay)}' and 'int'"
            )
        ) from None
    if not isinstance(delay, int | float):
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                f"'<=' not supported between instances of '{interp.type_name(delay)}' and 'int'"
            )
        )
    value = float(delay)
    if value != value:
        raise MontyExit(EXCEPTION_CLASSES["ValueError"]("Invalid delay: NaN (not a number)"))
    if non_positive:
        return 0.0
    return min(value, _SLEEP_MAX)


def build_asyncio(interp: Any) -> Any:
    """The ``asyncio`` module: the entry points the reference documents and nothing else."""
    from pymonty.rt.exceptions import register_exception_class
    from pymonty.rt.stdlib._facade import fn, klass, module

    register_exception_class("InvalidStateError", _InvalidStateError)
    attrs: dict[str, Any] = {
        "ALL_COMPLETED": ALL_COMPLETED,
        "FIRST_COMPLETED": FIRST_COMPLETED,
        "FIRST_EXCEPTION": FIRST_EXCEPTION,
        "InvalidStateError": klass(
            interp, "InvalidStateError", _InvalidStateError, "asyncio.InvalidStateError"
        ),
        "Task": klass(interp, "Task", Task, display="_asyncio.Task"),
        "create_task": fn("create_task", _bind(interp, _create_task)),
        "gather": fn("gather", _bind(interp, _gather)),
        "run": fn("run", _bind(interp, _run)),
        "sleep": fn("sleep", _bind(interp, _sleep)),
        "wait": fn("wait", _bind(interp, _wait)),
        "__name__": "asyncio",
    }
    return module("asyncio", attrs)


def _bind(interp: Any, func: Any) -> Any:
    def call(*args: Any, **kwargs: Any) -> Any:
        return func(interp, *args, **kwargs)

    call.__name__ = func.__name__.lstrip("_")
    return call


#: What a host returns for an async external call, and what a test's fixture uses.
def external_future(
    thunk: Any = None, *, value: Any = _UNSET, error: BaseException | None = None
) -> Future:
    return Future(thunk, value, error)


def resolved_future(value: Any) -> Future:
    return Future(None, value)


def failed_future(error: BaseException) -> Future:
    return Future(None, _UNSET, error)


for _cls in (Coroutine, Gather, Wait, Future, Sleep):
    _cls.__name__ = "coroutine"
del _cls
