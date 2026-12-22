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
  (``Interpreter.capture_suspensions``), so the common path pays nothing.

Generators are the first implementation (kind ``GENERATOR``), and phase P3 adds the two host
boundaries on the same objects:

* An **external call** parks with a :class:`ParkRequest` naming the function and its arguments, and
  resumes with the host's :class:`CallAnswer` (a value or an exception).
* An **undefined name** parks with a :class:`ParkRequest` naming the variable, and resumes with a
  :class:`LookupAnswer` — or an unanswered one, which leaves the name undefined so the sandbox
  raises ``NameError``.

:class:`FeedDriver` owns one feed's body thread and the journal of answers it has handed back. The
public snapshot objects live in :mod:`pymonty.snapshots`; this module is only the protocol, so
P4's ``await`` can park through the same driver.
"""

from __future__ import annotations

import contextlib
import queue
import threading
from typing import Any

from pymonty.errors import MontyConversionError, SourceRange
from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from pymonty.rt.frame import undefined_name

GENERATOR = "generator"
EXTERNAL = "external"
AWAIT = "await"
NAME_LOOKUP = "name_lookup"


class Handoff:
    """A two-way rendezvous between a parked body and its resumer."""

    __slots__ = ("_from_body", "_to_body")

    def __init__(self) -> None:
        self._to_body: queue.Queue[Any] = queue.Queue()
        self._from_body: queue.Queue[Any] = queue.Queue()

    # -- body side ------------------------------------------------------------------------------
    def park(self, payload: Any) -> Any:
        """Publish ``payload`` and block until the resumer answers."""
        self._from_body.put(("event", payload))
        return self._to_body.get()

    def finish(self, result: Any, error: BaseException | None = None) -> None:
        """Report completion: the body will not park again."""
        self._from_body.put(("finish", result, error))

    # -- resumer side ---------------------------------------------------------------------------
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


# -- what travels across the rendezvous -----------------------------------------------------


class DeferredName:
    """A name no scope, global, builtin or external lookup could resolve.

    ``Frame.load`` would raise ``NameError`` at once; while a feed is parking-capable it hands this
    marker back instead, so the *use* of the name decides what the host is asked: a call parks a
    :class:`ParkRequest` for a host function, a bare read parks one for a name lookup.
    """

    __slots__ = ("name",)

    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return f"<unresolved name {self.name!r}>"


class _Unhandled:
    """The host declined to answer: the call raises ``NameError``, leaving the name undefined."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "<unhandled>"


UNHANDLED = _Unhandled()


class ParkRequest:
    """What a parked body is waiting for, in terms the host can answer.

    ``args``/``kwargs`` are sandbox values; the snapshot layer exports them for the host, while the
    journal records the exported form so a dump can replay the feed without the host callables.
    """

    __slots__ = (
        "args",
        "function_name",
        "futures",
        "is_os_function",
        "kind",
        "kwargs",
        "position",
        "variable_name",
    )

    def __init__(
        self,
        kind: str,
        *,
        function_name: str | None = None,
        variable_name: str | None = None,
        args: tuple[Any, ...] = (),
        kwargs: dict[str, Any] | None = None,
        position: SourceRange | None = None,
        is_os_function: bool = False,
        futures: tuple[int, ...] = (),
    ) -> None:
        self.kind = kind
        self.function_name = function_name
        self.variable_name = variable_name
        self.args = args
        self.kwargs = {} if kwargs is None else kwargs
        self.position = position
        self.is_os_function = is_os_function
        #: The host futures an ``AWAIT`` suspension is waiting for, by call id.
        self.futures = futures

    @property
    def name(self) -> str:
        """The call's or the variable's name, whichever this request is about."""
        return self.function_name if self.function_name is not None else (self.variable_name or "")

    def __repr__(self) -> str:
        return f"ParkRequest({self.kind!r}, name={self.name!r}, args={self.args!r})"


class CallAnswer:
    """The host's answer to a parked host call: a returned value or a raised exception.

    ``error`` is a native exception instance; the body re-raises it inside the sandbox so ordinary
    ``except`` clauses see it.
    """

    __slots__ = ("error", "value")

    def __init__(self, value: Any = None, error: BaseException | None = None) -> None:
        self.value = value
        self.error = error

    def __repr__(self) -> str:
        if self.error is not None:
            return f"CallAnswer(error={self.error!r})"
        return f"CallAnswer(value={self.value!r})"


class FutureAnswer:
    """The host's answer to a batched await: one outcome per pending call id."""

    __slots__ = ("results",)

    def __init__(self, results: dict[int, Any]) -> None:
        self.results = results

    def __repr__(self) -> str:
        return f"FutureAnswer(results={self.results!r})"


class LookupAnswer:
    """The host's answer to a parked name lookup: a binding, or nothing at all."""

    __slots__ = ("found", "value")

    def __init__(self, found: bool, value: Any = None) -> None:
        self.found = found
        self.value = value

    def __repr__(self) -> str:
        return f"LookupAnswer(found={self.found}, value={self.value!r})"


# -- source positions -----------------------------------------------------------------------


class _LineIndex:
    """UTF-8 byte offsets for the lines of one source, so spans can become ``SourceRange``s."""

    __slots__ = ("_lines", "_starts")

    def __init__(self, source: str) -> None:
        self._lines = source.splitlines(keepends=True)
        starts = [0]
        for line in self._lines:
            starts.append(starts[-1] + len(line.encode()))
        self._starts = starts

    def offset(self, lineno: int, col: int) -> int:
        index = lineno - 1
        if index < 0:
            return 0
        if index >= len(self._starts):
            return self._starts[-1]
        start = self._starts[index]
        if index >= len(self._lines):
            return start
        return start + len(self._lines[index][:col].encode())


def position_of(
    program: Any, span: tuple[int, int, int, int], filename: str
) -> SourceRange | None:
    """The reference's ``SourceRange`` for an IR span: UTF-8 byte offsets, ``end`` exclusive."""
    index = _line_index(program)
    if index is None:
        return None
    lineno, col, end_lineno, end_col = span
    return SourceRange(filename, index.offset(lineno, col), index.offset(end_lineno, end_col))


#: The few most recent ``(program, index)`` pairs. The program identity is checked on every hit, so
#: an evicted-then-reallocated address cannot serve a stale index; the bound keeps the cache from
#: pinning every feed's parse tree for the life of a session.
_LINE_INDEXES: dict[int, tuple[Any, _LineIndex]] = {}
_LINE_INDEX_LIMIT = 4


def _line_index(program: Any) -> _LineIndex | None:
    """The line index for a parsed program's source, built once per program."""
    source = getattr(program, "source", None)
    if not isinstance(source, str):
        return None
    key = id(program)
    cached = _LINE_INDEXES.get(key)
    if cached is not None and cached[0] is program:
        return cached[1]
    index = _LineIndex(source)
    if len(_LINE_INDEXES) >= _LINE_INDEX_LIMIT:
        _LINE_INDEXES.pop(next(iter(_LINE_INDEXES)))
    _LINE_INDEXES[key] = (program, index)
    return index


# -- the body-side hooks the interpreter calls ----------------------------------------------------


def unresolved_name(interp: Any, name: str) -> Any:
    """What ``Interpreter.name_missing`` should do with a name nothing resolved.

    ``None`` keeps the core behaviour (a host-function proxy, or ``NameError``). A non-callable
    ``external_lookup`` entry is bound here instead of raising, which is what Monty documents:
    the value is cached in the sandbox namespace, so later host-side changes to the entry are not
    observed and every read sees one sandbox object. A parking feed that has to ask the host for a
    name the lookup does not hold gets a :class:`DeferredName`.
    """
    from pymonty.rt.externals import import_lookup_value

    lookup = interp.external_lookup
    if name in lookup:
        host = lookup[name]
        if callable(host):
            return None
        value = import_lookup_value(host, _host_objects(interp))
        _bind_lookup_value(interp, name, value)
        return value
    if getattr(interp, "park_on_host", None) is None:
        return None
    return DeferredName(name)


def _bind_lookup_value(interp: Any, name: str, value: Any) -> None:
    """Cache a converted ``external_lookup`` value in the snippet's own namespace."""
    frame = interp.current_frame
    if frame is not None:
        frame.globals[name] = value


def deferred_name(interp: Any, marker: DeferredName, node: Any, frame: Any) -> Any:
    """A bare read of an unresolved name: park a name lookup and bind whatever the host answers."""
    driver = getattr(interp, "park_on_host", None)
    if driver is None:
        raise MontyExit(
            EXCEPTION_CLASSES["NameError"](undefined_name(marker.name)), [frame.entry()]
        )
    request = ParkRequest(
        NAME_LOOKUP,
        variable_name=marker.name,
        position=position_of(frame.program, node.span, driver.filename_for(frame.program)),
    )
    answer = driver.park_name(request)
    if not isinstance(answer, LookupAnswer) or not answer.found:
        raise MontyExit(
            EXCEPTION_CLASSES["NameError"](undefined_name(marker.name)), [frame.entry()]
        )
    # A lookup value the sandbox cannot model is the host's own mistake, so it fails host-side.
    from pymonty.rt.externals import import_lookup_value

    awaitable = _crossing_awaitable(answer.value)
    if awaitable is not None:
        return awaitable
    value = import_lookup_value(answer.value, _host_objects(interp))
    _bind_lookup_value(interp, marker.name, value)
    return value


def deferred_call(
    interp: Any,
    marker: DeferredName,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    node: Any,
    frame: Any,
) -> Any:
    """A call of an unresolved name: park it as a host-function call, like Monty's own external."""
    driver = getattr(interp, "park_on_host", None)
    if driver is None:
        raise MontyExit(
            EXCEPTION_CLASSES["NameError"](undefined_name(marker.name)), [frame.entry()]
        )
    from pymonty.rt.externals import export_arguments

    wire_args, wire_kwargs = export_arguments(args, kwargs, _host_objects(interp))
    request = ParkRequest(
        EXTERNAL,
        function_name=marker.name,
        args=wire_args,
        kwargs=wire_kwargs,
        position=position_of(frame.program, node.span, driver.filename_for(frame.program)),
    )
    return _answer_call(interp, driver.park_call(request), frame, marker.name)


def external_result(
    interp: Any, name: str, func: Any, args: tuple[Any, ...], kwargs: dict[str, Any]
) -> Any:
    """Run one ``external_lookup`` call: parked for ``feed_start``, direct for ``feed_run``.

    The direct path still counts against ``max_suspensions`` (Monty counts every host call) and
    records the call in the feed's journal, which is what a session dump replays.
    """
    from pymonty.rt.externals import export_arguments

    wire_args, wire_kwargs = export_arguments(args, kwargs, _host_objects(interp))
    driver = getattr(interp, "park_on_host", None)
    if driver is None:
        _count_suspension(interp)
        result = _call_host(interp, func, wire_args, wire_kwargs)
        _journal_run_call(interp, name, wire_args, wire_kwargs, result)
        return result
    frame = interp.current_frame
    position = None
    if frame is not None and driver.call_span is not None:
        position = position_of(frame.program, driver.call_span, driver.filename_for(frame.program))
    request = ParkRequest(
        EXTERNAL, function_name=name, args=wire_args, kwargs=wire_kwargs, position=position
    )
    return _answer_call(interp, driver.park_call(request), frame, name)


def _call_host(interp: Any, func: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    """Make one host call and return its result as a sandbox value.

    A host exception arrives as the sandbox class it maps to, and a result the sandbox cannot
    model raises the reference's ``TypeError`` — at the call site, where ``except`` can catch it.
    """
    from pymonty.rt.externals import import_result, sandbox_exception

    try:
        value = func(*args, **kwargs)
    except MontyExit:
        raise
    except BaseException as exc:
        raise MontyExit(sandbox_exception(exc)) from None
    awaitable = _crossing_awaitable(value)
    if awaitable is not None:
        return awaitable
    try:
        return import_result(value, _host_objects(interp))
    except (TypeError, ValueError) as exc:
        raise MontyExit(sandbox_exception(exc)) from None


def _crossing_awaitable(value: Any) -> Any:
    """A host result that is an awaitable, as the sandbox future it crosses as.

    A host ``async def`` returns a coroutine and an already-awaited answer may carry one of the
    scheduler's own futures; both reach the snippet as the future ``await`` waits on.
    """
    from pymonty.rt.stdlib.aio import host_future

    return host_future(value)


def _host_objects(interp: Any) -> Any:
    """The session's host-object table, which is what makes a wrapped instance cross."""
    from pymonty.rt.hostobjects import store_for

    return store_for(interp)


def _answer_call(interp: Any, answer: Any, frame: Any, name: str) -> Any:
    """Turn the host's answer to a call into the sandbox value (or the error it raises)."""
    from pymonty.rt.externals import import_result, sandbox_exception

    entries = [] if frame is None else [frame.entry()]
    if answer is UNHANDLED:
        raise MontyExit(EXCEPTION_CLASSES["NameError"](undefined_name(name)), entries)
    if not isinstance(answer, CallAnswer):
        raise MontyExit(
            EXCEPTION_CLASSES["RuntimeError"](f"unsupported answer for the call to '{name}'"),
            entries,
        )
    if answer.error is not None:
        raise MontyExit(sandbox_exception(answer.error), entries)
    awaitable = _crossing_awaitable(answer.value)
    if awaitable is not None:
        return awaitable
    try:
        return import_result(answer.value, _host_objects(interp))
    except (TypeError, ValueError) as exc:
        raise MontyExit(sandbox_exception(exc), entries) from None


def _count_suspension(interp: Any) -> None:
    """Charge one host call against ``max_suspensions``, as Monty's resource tracker does."""
    limit = getattr(interp, "suspensions_allowed", None)
    if limit is None:
        return
    interp.suspension_count = getattr(interp, "suspension_count", 0) + 1
    if interp.suspension_count > limit:
        raise MontyExit(EXCEPTION_CLASSES["RuntimeError"](f"suspension limit {limit} exceeded"))


def _journal_run_call(
    interp: Any, name: str, args: tuple[Any, ...], kwargs: dict[str, Any], result: Any
) -> None:
    """Record a directly-answered host call, so a dump can replay the feed without the callable."""
    journal = getattr(interp, "host_journal", None)
    if journal is None:
        return
    from pymonty.convert import export_value

    journal.append(
        {
            "kind": EXTERNAL,
            "function_name": name,
            "args": [export_value(arg) for arg in args],
            "kwargs": {key: export_value(value) for key, value in kwargs.items()},
            "answer": export_value(result),
        }
    )


# -- the driving side -----------------------------------------------------------------------


class FeedDriver:
    """One feed's body thread and the record of what the host answered.

    The body side parks through :meth:`park_call` / :meth:`park_name`; the resumer side collects
    the parked request with :meth:`next_event` and replies with :meth:`answer`. ``journal`` is the
    feed's answer log — it is what a dump serialises, so a restored session can reach the same
    suspension without repeating the host's side effects.
    """

    __slots__ = (
        "_finished",
        "_thread",
        "call_span",
        "filename",
        "handoff",
        "interp",
        "journal",
        "programs",
        "request",
        "started",
    )

    def __init__(
        self,
        interp: Any,
        journal: list[dict[str, Any]],
        filename: str,
        programs: dict[int, str] | None = None,
    ) -> None:
        self.interp = interp
        self.journal = journal
        self.filename = filename
        #: Every feed's source name by ``id(program)``, so a park inside a function defined by an
        #: earlier feed reports *that* feed's name and offsets.
        self.programs = programs
        self.handoff = Handoff()
        self.request: ParkRequest | None = None
        #: The span of the call being dispatched, so a park reports the call, not the statement.
        self.call_span: tuple[int, int, int, int] | None = None
        self.started = False
        self._finished = False
        self._thread: threading.Thread | None = None

    def filename_for(self, program: Any) -> str:
        """The source name the given program was parsed from.

        A feed is numbered (``<python-input-N>``); an ``eval``/``exec`` string, which no feed owns,
        keeps its own name (``<string>``).
        """
        if self.programs is not None:
            found = self.programs.get(id(program))
            if found is not None:
                return found
        name = getattr(program, "filename", None)
        return name if isinstance(name, str) and name else self.filename

    # -- resumer side ---------------------------------------------------------------------------
    def start(self, body: Any) -> None:
        """Begin the body on its own thread: it runs until it parks or finishes."""
        self.started = True
        self.interp.park_on_host = self
        self._thread = threading.Thread(
            target=self._run, args=(body,), name="pymonty-feed", daemon=True
        )
        self._thread.start()

    def next_event(self) -> tuple[str, Any]:
        """Wait for the body: a ``parked`` request, a ``complete`` value or a ``failed`` error."""
        event = self.handoff.wait()
        if event[0] == "finish":
            self._finished = True
            self.interp.park_on_host = None
            _, result, error = event
            if error is not None:
                return ("failed", error)
            return ("complete", result)
        self.interp.resume_suspension()
        request = event[1]
        self.request = request
        return ("parked", request)

    def answer(self, answer: Any) -> None:
        """Reply to the parked request and record it in the journal."""
        request = self.request
        if request is None:  # pragma: no cover - defensive: no park to answer
            raise RuntimeError("no suspension is waiting for an answer")
        self.request = None
        if request.kind == EXTERNAL:
            self.journal.append(_external_record(request, answer))
        elif request.kind == AWAIT:
            self.journal.append(
                {
                    "kind": AWAIT,
                    "call_ids": list(request.futures),
                    "results": {
                        str(call_id): _export(value)
                        for call_id, value in _future_results(answer).items()
                        if not isinstance(value, BaseException)
                    },
                    "errors": {
                        str(call_id): {"type": type(value).__name__, "message": str(value)}
                        for call_id, value in _future_results(answer).items()
                        if isinstance(value, BaseException)
                    },
                }
            )
        else:
            self.journal.append(
                {
                    "kind": NAME_LOOKUP,
                    "variable_name": request.variable_name,
                    "found": bool(isinstance(answer, LookupAnswer) and answer.found),
                    "value": _export(answer.value)
                    if isinstance(answer, LookupAnswer) and answer.found
                    else None,
                }
            )
        self.handoff.resume(answer)

    def journal_lookup(self, index: int) -> dict[str, Any] | None:
        """The recorded answer for the ``index``-th suspension of this feed, if there is one."""
        if 0 <= index < len(self.journal):
            return self.journal[index]
        return None

    def close(self) -> None:
        """Unpark the body so its thread unwinds when the session goes away."""
        if self._finished:
            return
        self._finished = True
        with contextlib.suppress(Exception):
            self.handoff.close()

    @property
    def finished(self) -> bool:
        return self._finished

    # -- body side ------------------------------------------------------------------------------
    def park_futures(self, pending: list[Any]) -> None:
        """Hand every future no task can resolve to the host, and apply what it answers.

        This is the scheduler's idle point: when every task is blocked on an external future, the
        reference yields that whole set to the host at once (its ``ResolveFutures`` suspension), so
        one park covers a ``gather`` of host calls instead of one round trip each.
        """
        request = ParkRequest(
            AWAIT,
            futures=tuple(future.call_id for future in pending),
            position=self._current_position(),
        )
        answer = self._exchange(request)
        if not isinstance(answer, FutureAnswer):
            raise MontyExit(
                EXCEPTION_CLASSES["RuntimeError"]("unsupported answer for a set of host futures")
            )
        for future in pending:
            outcome = answer.results.get(future.call_id)
            if isinstance(outcome, BaseException):
                future.fail(outcome)
            else:
                future.resolve(outcome)

    def _current_position(self) -> SourceRange | None:
        frame = self.interp.current_frame
        if frame is None or self.call_span is None:
            return None
        return position_of(frame.program, self.call_span, self.filename_for(frame.program))

    def park_call(self, request: ParkRequest) -> Any:
        return self._exchange(request)

    def park_name(self, request: ParkRequest) -> Any:
        return self._exchange(request)

    def _exchange(self, request: ParkRequest) -> Any:
        if threading.current_thread() is not self._thread and not self._in_task():
            # A generator body runs on its own thread, which the feed's resumer cannot reach: the
            # two hand-offs would wait on each other. Phase P4's unified async protocol fixes it.
            raise MontyExit(
                EXCEPTION_CLASSES["NotImplementedError"](
                    "a host call inside a generator cannot suspend until phase P4"
                )
            )
        if request.kind == EXTERNAL:
            _count_suspension(self.interp)
        self.interp.park(request.kind, request)
        reply = self.handoff.park(request)
        if reply is CLOSE:
            raise MontyExit(
                EXCEPTION_CLASSES["RuntimeError"](
                    "the session was closed while a feed was suspended"
                )
            )
        return reply

    def _in_task(self) -> bool:
        """Whether this thread is a scheduler task: one may park on the host as the body does."""
        loop = getattr(self.interp, "async_loop", None)
        return loop is not None and loop.job is not None

    def _run(self, body: Any) -> None:
        try:
            value = body()
        except MontyExit as exc:
            self.handoff.finish(None, exc)
            return
        except MontyConversionError as exc:
            # The host supplied a value the sandbox cannot model: that is a host-side failure,
            # reported as such instead of as a broken feed.
            self.handoff.finish(None, exc)
            return
        except BaseException as exc:  # a bug in the evaluator must not die silently
            self.handoff.finish(
                None, MontyExit(EXCEPTION_CLASSES["RuntimeError"](f"feed failed: {exc}"))
            )
            return
        self.handoff.finish(value)


def host_result(value: Any) -> Any:
    """A host call's return value as the sandbox sees it.

    An awaitable (an async host function's future) crosses as itself: the reference's host hands
    one back for every async external call, and the scheduler owns it from there.
    """
    from pymonty.rt.stdlib.aio import host_future

    awaitable = host_future(value)
    if awaitable is not None:
        return awaitable
    from pymonty.convert import import_external_result

    return import_external_result(value)


def _export(value: Any) -> Any:
    """The host form of a sandbox value, for the journal a dump serialises."""
    from pymonty.convert import export_value

    return export_value(value)


def _external_record(request: ParkRequest, answer: Any) -> dict[str, Any]:
    """One external call's journal line; an async answer records the future's call id."""
    from pymonty.rt.stdlib.aio import Future, is_awaitable

    record: dict[str, Any] = {
        "kind": EXTERNAL,
        "function_name": request.function_name,
        "args": [_export(arg) for arg in request.args],
        "kwargs": {key: _export(value) for key, value in request.kwargs.items()},
        "unhandled": answer is UNHANDLED,
        "answer": None if not isinstance(answer, CallAnswer) else _export(answer.value),
        "exc_type": None
        if not isinstance(answer, CallAnswer) or answer.error is None
        else type(answer.error).__name__,
        "message": None
        if not isinstance(answer, CallAnswer) or answer.error is None
        else str(answer.error),
    }
    if isinstance(answer, CallAnswer) and is_awaitable(answer.value):
        record["answer"] = None
        record["future"] = {
            "call_id": answer.value.call_id if isinstance(answer.value, Future) else 0
        }
    return record


def _future_results(answer: Any) -> dict[int, Any]:
    return answer.results if isinstance(answer, FutureAnswer) else {}


def journal_answer(entry: dict[str, Any]) -> Any:
    """Rebuild the reply a journal entry recorded, so a replay reaches the same suspension."""
    if entry["kind"] == AWAIT:
        results: dict[int, Any] = {
            int(call_id): value for call_id, value in entry.get("results", {}).items()
        }
        for call_id, error in entry.get("errors", {}).items():
            cls = EXCEPTION_CLASSES.get(error.get("type", ""), Exception)
            results[int(call_id)] = cls(error.get("message") or "")
        return FutureAnswer(results)
    if entry["kind"] == NAME_LOOKUP:
        return LookupAnswer(entry["found"], entry["value"])
    if entry.get("unhandled"):
        return UNHANDLED
    if entry.get("future") is not None:
        from pymonty.rt.stdlib.aio import Future

        return CallAnswer(value=Future.pending(int(entry["future"].get("call_id") or 0)))
    exc_type = entry.get("exc_type")
    if exc_type is not None:
        cls = EXCEPTION_CLASSES.get(exc_type, Exception)
        return CallAnswer(error=cls(entry.get("message") or ""))
    return CallAnswer(value=entry["answer"])
