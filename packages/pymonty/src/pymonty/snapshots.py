"""Serializable pause state, plus the terminal ``MontyComplete`` value.

The class shapes mirror ``pydantic_monty``: a ``FunctionSnapshot`` for an external or OS call, a
``NameLookupSnapshot`` for an undefined name, and a ``FutureSnapshot`` for async tasks. The sync
half of the protocol is live: ``MontySession.feed_start`` parks a feed at the first host boundary,
hands back one of these objects, and ``resume`` drives the feed to the next boundary or to
completion. Async snapshots stay stubs until phase P4.

A snapshot is a *cursor* on the session's suspended feed, not an owned copy of it: each one resumes
at most once, and only one suspension is live per session. :meth:`FunctionSnapshot.dump` therefore
serialises the suspended feed as a *journal* — the feed sources run so far plus every host answer
already given — instead of a heap image. ``load_snapshot`` replays that journal in a fresh session
to rebuild the same state and stops on the same park, which is faithful because the sandbox itself
is deterministic between host calls; it is also the reason a dump costs one replay per restore.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from pymonty.errors import SourceRange
from pymonty.rt.suspension import (
    AWAIT,
    NAME_LOOKUP,
    UNHANDLED,
    CallAnswer,
    FeedDriver,
    FutureAnswer,
    LookupAnswer,
    ParkRequest,
    journal_answer,
)

#: The dump wire format: a marker line, then one JSON document.
FORMAT = b"PYMONTY1\n"

_SESSION = "session"
_SUSPENDED = "suspended"

_PHASE = "phase P4 (asyncio)"


def _not_yet(action: str) -> NotImplementedError:
    return NotImplementedError(f"{action} lands in {_PHASE}")


class _Missing:
    """The ``resume()`` sentinel that tells an omitted lookup value from an explicit ``None``."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "<missing>"


_MISSING = _Missing()


def _envelope(state: bytes) -> dict[str, Any]:
    """Parse a dump, rejecting bytes this build did not write."""
    if not isinstance(state, bytes | bytearray | memoryview):
        raise TypeError(f"a dump must be bytes, not {type(state).__name__}")
    raw = bytes(state)
    if not raw.startswith(FORMAT):
        raise ValueError("not a pymonty dump")
    payload = json.loads(raw[len(FORMAT) :])
    if not isinstance(payload, dict):
        raise ValueError("not a pymonty dump")
    return payload


def _serialize(payload: dict[str, Any]) -> bytes:
    try:
        body = json.dumps(payload, sort_keys=True).encode()
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"cannot dump the session: {exc}") from None
    return FORMAT + body


class _SnapshotBase:
    """Shared dump/round-trip plumbing: snapshots are plain serializable records."""

    kind = "snapshot"

    def to_dict(self) -> dict[str, Any]:
        raise NotImplementedError

    def dump(self) -> bytes:
        """Serialize this snapshot, so a paused run can be restored in a fresh session."""
        cursor = getattr(self, "cursor", None)
        state = None if cursor is None else cursor.pending_payload()
        return _serialize({"snapshot": self.to_dict(), "state": state})

    @classmethod
    def load(cls, state: bytes) -> Any:
        payload = _envelope(state)
        record = payload.get("snapshot")
        if not isinstance(record, dict) or record.get("kind") != cls.kind:
            raise ValueError(f"not a {cls.__name__} dump")
        return cls._from_dict(record)

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> Any:
        raise NotImplementedError


class _Cursor:
    """The live side of one snapshot: the parked feed, and whether this snapshot has been spent."""

    __slots__ = ("call_id", "claimed", "driver", "request", "state")

    def __init__(
        self, state: SessionState, driver: FeedDriver, request: ParkRequest, call_id: int
    ) -> None:
        self.state = state
        self.driver = driver
        self.request = request
        self.call_id = call_id
        self.claimed = False

    def claim(self) -> None:
        if self.claimed:
            raise RuntimeError("snapshot has already been resumed")
        self.claimed = True

    def advance(self, answer: Any) -> Any:
        """Answer the parked request and drive the feed to its next park or completion."""
        self.claim()
        self.driver.answer(answer)
        return self.state.continue_feed(self.driver)

    def pending_payload(self) -> dict[str, Any]:
        if self.claimed:
            raise RuntimeError("cannot dump a snapshot that has already been resumed")
        return self.state.pending_payload(self)

    def __repr__(self) -> str:
        return f"<cursor call_id={self.call_id}>"


def _parse_call_answer(result: Any) -> Any:
    """``FunctionSnapshot.resume``'s four answer shapes, before anything is consumed."""
    if not isinstance(result, dict):
        raise TypeError(
            f"resume() expects a dict such as {{'return_value': ...}}, not {type(result).__name__}"
        )
    known = {"return_value", "exception", "future", "exc_type", "message"}
    if result.keys() - known or len(result) != (
        2 if "exc_type" in result and "message" in result else 1
    ):
        raise TypeError(
            "resume() takes exactly one answer: {'return_value': ...}, {'exception': ...}, "
            "{'exc_type': ..., 'message': ...} or {'future': ...}"
        )
    if "return_value" in result:
        return CallAnswer(value=result["return_value"])
    if "exception" in result:
        error = result["exception"]
        if not isinstance(error, BaseException):
            raise TypeError("resume() 'exception' must be an exception instance")
        return CallAnswer(error=error)
    if "future" in result:
        from pymonty.rt.stdlib import aio

        future = result["future"]
        answer = future if aio.is_awaitable(future) else aio.resolved_future(future)
        return CallAnswer(value=answer)
    if "exc_type" in result:
        from pymonty.rt.exceptions import EXCEPTION_CLASSES

        name = result["exc_type"]
        cls = EXCEPTION_CLASSES.get(name)
        if cls is None:
            raise RuntimeError(f"unknown exception type {name!r}")
        message = result.get("message")
        return CallAnswer(error=cls() if message is None else cls(message))
    raise TypeError(
        "resume() expects one of {'return_value': ...}, {'exception': ...}, "
        "{'exc_type': ..., 'message': ...} or {'future': ...}"
    )


def _export_args(args: tuple[Any, ...]) -> tuple[Any, ...]:
    from pymonty.convert import export_value

    return tuple(export_value(arg) for arg in args)


def _export_kwargs(kwargs: dict[str, Any]) -> dict[str, Any]:
    from pymonty.convert import export_value

    return {key: export_value(value) for key, value in kwargs.items()}


@dataclass(frozen=True, slots=True)
class FunctionSnapshot(_SnapshotBase):
    """A suspended external or OS call, waiting for the host's answer."""

    kind = "function"

    call_id: int
    function_name: str
    args: tuple[Any, ...] = ()
    kwargs: dict[str, Any] = field(default_factory=dict)
    position: SourceRange | None = None
    is_os_function: bool = False
    is_async: bool = False
    script_name: str = "main.py"
    object_id: Any = None
    cursor: Any = field(default=None, compare=False, repr=False)

    def resume(self, result: dict[str, Any]) -> Any:
        """Resume with the call's outcome: a return value or a raised exception.

        The shapes are ``{'return_value': v}``, ``{'exception': exc}`` and
        ``{'exc_type': 'ValueError', 'message': ...}``; ``{'future': ...}`` needs phase P4.
        """
        cursor = self._live()
        return cursor.advance(_parse_call_answer(result))

    def resume_not_handled(self) -> Any:
        """Let the sandbox raise the call's own not-found error (``NameError``)."""
        cursor = self._live()
        if not self.is_os_function:
            raise RuntimeError("resume_not_handled() is only valid for OS function snapshots")
        return cursor.advance(UNHANDLED)

    def resume_auto(self) -> Any:
        """Answer from the feed's ``external_lookup``, then drive to the next snapshot."""
        cursor = self._live()
        return cursor.advance(cursor.state.auto_call(cursor.request))

    def _live(self) -> _Cursor:
        if self.cursor is None:
            raise RuntimeError(
                "this snapshot is a detached record — restore it with session.load_snapshot()"
            )
        return self.cursor

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "call_id": self.call_id,
            "function_name": self.function_name,
            "args": list(self.args),
            "kwargs": self.kwargs,
            "position": None if self.position is None else self.position.dict(),
            "is_os_function": self.is_os_function,
            "is_async": self.is_async,
            "script_name": self.script_name,
        }

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> FunctionSnapshot:
        position = data.get("position")
        return cls(
            call_id=data["call_id"],
            function_name=data["function_name"],
            args=tuple(data.get("args") or ()),
            kwargs=dict(data.get("kwargs") or {}),
            position=None if position is None else SourceRange(**position),
            is_os_function=bool(data.get("is_os_function")),
            is_async=bool(data.get("is_async")),
            script_name=data.get("script_name", "main.py"),
        )

    def __repr__(self) -> str:
        return (
            f"FunctionSnapshot(call_id={self.call_id}, function_name={self.function_name!r}, "
            f"args={self.args!r}, kwargs={self.kwargs!r})"
        )


def _function_from_dict(cls: Any, data: dict[str, Any]) -> Any:
    position = data.get("position")
    return cls(
        call_id=data["call_id"],
        function_name=data["function_name"],
        args=tuple(data.get("args") or ()),
        kwargs=dict(data.get("kwargs") or {}),
        position=None if position is None else SourceRange(**position),
        is_os_function=bool(data.get("is_os_function")),
        script_name=data.get("script_name", "main.py"),
    )


@dataclass(frozen=True, slots=True)
class AsyncFunctionSnapshot(_SnapshotBase):
    """Async counterpart of :class:`FunctionSnapshot`; ``resume`` returns an awaitable."""

    kind = "async_function"

    call_id: int
    function_name: str
    args: tuple[Any, ...] = ()
    kwargs: dict[str, Any] = field(default_factory=dict)
    position: SourceRange | None = None
    is_os_function: bool = False
    is_async: bool = True
    script_name: str = "main.py"
    object_id: Any = None

    async def resume(self, result: dict[str, Any]) -> Any:
        raise _not_yet("resuming an AsyncFunctionSnapshot")

    async def resume_not_handled(self) -> Any:
        raise _not_yet("resume_not_handled")

    async def resume_auto(self) -> Any:
        raise _not_yet("resume_auto")

    to_dict = FunctionSnapshot.to_dict
    _from_dict = classmethod(lambda cls, data: _function_from_dict(cls, data))
    __repr__ = FunctionSnapshot.__repr__


@dataclass(frozen=True, slots=True)
class NameLookupSnapshot(_SnapshotBase):
    """Execution suspended on a name the sandbox does not define; the host may supply it."""

    kind = "name_lookup"

    variable_name: str
    position: SourceRange | None = None
    script_name: str = "main.py"
    object_id: Any = None
    cursor: Any = field(default=None, compare=False, repr=False)

    def resume(self, *, value: Any = _MISSING) -> Any:
        """Bind the name to ``value``, or leave it undefined (omitted) so the sandbox raises."""
        answer = LookupAnswer(False) if value is _MISSING else LookupAnswer(True, value)
        return self.cursor.advance(answer)

    def resume_auto(self) -> Any:
        """Answer from the feed's ``external_lookup``; an unknown name stays undefined."""
        return self.cursor.advance(self.cursor.state.auto_lookup(self.variable_name))

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "variable_name": self.variable_name,
            "position": None if self.position is None else self.position.dict(),
            "script_name": self.script_name,
        }

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> NameLookupSnapshot:
        position = data.get("position")
        return cls(
            variable_name=data["variable_name"],
            position=None if position is None else SourceRange(**position),
            script_name=data.get("script_name", "main.py"),
        )

    def __repr__(self) -> str:
        return f"NameLookupSnapshot(variable_name={self.variable_name!r})"


@dataclass(frozen=True, slots=True)
class AsyncNameLookupSnapshot(NameLookupSnapshot):
    kind = "async_name_lookup"

    async def resume(self, value: Any = _MISSING) -> Any:
        del value
        raise _not_yet("resuming an AsyncNameLookupSnapshot")

    async def resume_not_handled(self) -> Any:
        raise _not_yet("resume_not_handled")

    async def resume_auto(self) -> Any:
        raise _not_yet("resume_auto")

    to_dict = NameLookupSnapshot.to_dict
    __repr__ = NameLookupSnapshot.__repr__


@dataclass(frozen=True, slots=True)
class FutureSnapshot(_SnapshotBase):
    """Every sandbox task is blocked on external futures; ``pending_call_ids`` names them.

    One park covers the whole set, which is what makes a ``gather`` of async host calls a single
    host round trip. ``resume`` answers them all at once: a value resolves that future, an
    exception instance fails it. ``resume_auto`` takes the answers from the session's own
    ``external_lookup``, which for the reference's inline host means settling them now.
    """

    kind = "future"

    pending_call_ids: tuple[int, ...] = ()
    position: SourceRange | None = None
    script_name: str = "main.py"
    cursor: Any = field(default=None, compare=False, repr=False)

    def resume(self, results: dict[int, Any]) -> Any:
        cursor = self._live()
        if not isinstance(results, dict):
            raise TypeError(
                f"resume() expects a dict of call id -> outcome, not {type(results).__name__}"
            )
        return cursor.advance(FutureAnswer({int(key): value for key, value in results.items()}))

    def resume_auto(self) -> Any:
        cursor = self._live()
        pending = self._pending(cursor)
        results: dict[int, Any] = {}
        for call_id, future in pending.items():
            future.settle()
            results[call_id] = future.error if future.state == "failed" else future.result
        return cursor.advance(FutureAnswer(results))

    def _pending(self, cursor: Any) -> dict[int, Any]:
        """The live futures this snapshot waits for, by call id."""
        loop = getattr(cursor.driver.interp, "async_loop", None)
        if loop is None:
            return {}
        return {
            call_id: loop.futures[call_id]
            for call_id in self.pending_call_ids
            if call_id in loop.futures
        }

    def _live(self) -> _Cursor:
        if self.cursor is None:
            raise RuntimeError(
                "this snapshot is a detached record — restore it with session.load_snapshot()"
            )
        return self.cursor

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "pending_call_ids": list(self.pending_call_ids),
            "position": None if self.position is None else self.position.dict(),
            "script_name": self.script_name,
        }

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> FutureSnapshot:
        position = data.get("position")
        return cls(
            pending_call_ids=tuple(data.get("pending_call_ids") or ()),
            position=None if position is None else SourceRange(**position),
            script_name=data.get("script_name", "main.py"),
        )

    def __repr__(self) -> str:
        return f"FutureSnapshot(pending_call_ids={list(self.pending_call_ids)!r})"


@dataclass(frozen=True, slots=True)
class AsyncFutureSnapshot(FutureSnapshot):
    kind = "async_future"

    async def resume(self, results: dict[int, Any]) -> Any:
        del results
        raise _not_yet("resuming an AsyncFutureSnapshot")

    async def resume_auto(self) -> Any:
        raise _not_yet("resume_auto")

    to_dict = FutureSnapshot.to_dict
    __repr__ = FutureSnapshot.__repr__


class MontyComplete:
    """The result of a completed run; ``.output`` converts the sandbox value to a host object."""

    __slots__ = ("_value",)

    def __init__(self, value: Any) -> None:
        self._value = value

    @property
    def output(self) -> Any:
        from pymonty.convert import export_value

        return export_value(self._value)

    def __repr__(self) -> str:
        return f"MontyComplete(output={self.output!r})"


# -- the session side -----------------------------------------------------------------------


def _runtime_error(exc: BaseException) -> Any:
    from pymonty.api import _runtime_error as convert

    return convert(exc)


def _silent_sink() -> Any:
    """A sink that discards output: a replay must not repeat the feed's prints."""
    from pymonty.streams import CollectString

    return CollectString(max_bytes=None)


def _run_body(interp: Any, frame: Any) -> Any:
    """Run a feed body with the host stack its own recursion ceiling needs.

    ``feed_run`` raises the host limit around the walk for this reason: a snippet's
    ``RecursionError`` must come from the sandbox ceiling, not from the host running out of
    stack first on a deep iterator chain. A parked body runs on its own thread, so the same
    headroom has to be established inside that thread rather than on the caller's.
    """
    from pymonty.api import _sandbox_stack

    with _sandbox_stack(interp.max_depth):
        return interp.run_module(frame)


def _filename(index: int) -> str:
    """The source name a feed's positions index, as the reference numbers them."""
    return f"<python-input-{index}>"


def _snapshot_from_park(
    state: SessionState, driver: FeedDriver, request: ParkRequest, call_id: int | None = None
) -> Any:
    """Wrap one parked request in the snapshot object the host sees.

    ``call_id`` is supplied when a restored dump re-announces the call it was taken at, so the
    restored snapshot names the same suspension as the original.
    """
    if call_id is None:
        state.call_id += 1
        call_id = state.call_id
    else:
        state.call_id = max(state.call_id, call_id)
    cursor = _Cursor(state, driver, request, call_id)
    if request.kind == AWAIT:
        return FutureSnapshot(
            pending_call_ids=request.futures,
            position=request.position,
            script_name=state.script_name,
            cursor=cursor,
        )
    if request.kind == NAME_LOOKUP:
        return NameLookupSnapshot(
            variable_name=request.variable_name or "",
            position=request.position,
            script_name=state.script_name,
            cursor=cursor,
        )
    return FunctionSnapshot(
        call_id=cursor.call_id,
        function_name=request.function_name or "",
        args=_export_args(request.args),
        kwargs=_export_kwargs(request.kwargs),
        position=request.position,
        is_os_function=request.is_os_function,
        script_name=state.script_name,
        cursor=cursor,
    )


class SessionState:
    """The pause/resume half of one session: the feeds it ran and the suspension it holds.

    ``feeds`` doubles as the dump format: each entry is the feed's source, its inputs and the
    journal of host answers, which is everything a replay needs to reach the same state.
    """

    __slots__ = (
        "call_id",
        "driver",
        "feeds",
        "fresh",
        "lookup",
        "poisoned",
        "programs",
        "script_name",
        "suspension_count",
    )

    def __init__(self, script_name: str) -> None:
        self.script_name = script_name
        self.feeds: list[dict[str, Any]] = []
        self.programs: dict[int, str] = {}
        self.driver: FeedDriver | None = None
        self.lookup: dict[str, Any] = {}
        self.call_id = 0
        self.suspension_count = 0
        self.fresh = True
        self.poisoned = False

    # -- feed bookkeeping -----------------------------------------------------------------------
    def ensure_idle(self) -> None:
        """Refuse a feed while a suspension waits: the reference's protocol error."""
        if self.poisoned:
            raise RuntimeError(
                "this session was discarded after a failed load — check out a fresh session"
            )
        if self.driver is not None:
            raise RuntimeError(
                "monty worker protocol error: feed called while a suspension is awaiting an answer"
            )

    def begin_feed(
        self, code: str, inputs: dict[str, Any], journal: list[dict[str, Any]]
    ) -> dict[str, Any]:
        from pymonty.convert import export_value

        record = {
            "code": code,
            "inputs": {key: export_value(value) for key, value in inputs.items()},
            "journal": journal,
            "script_name": self.script_name,
            "error": None,
        }
        self.feeds.append(record)
        self.fresh = False
        return record

    def register_program(self, program: Any, index: int) -> None:
        """Remember which feed a parsed program came from, for positions inside its functions."""
        self.programs[id(program)] = _filename(index)

    def end_feed(self, error: BaseException | None) -> None:
        self.driver = None
        if self.feeds:
            self.feeds[-1]["error"] = None if error is None else _error_record(error)

    def continue_feed(self, driver: FeedDriver) -> Any:
        """Wait for the body's next park or its completion, and wrap either one."""
        kind, payload = driver.next_event()
        if kind == "complete":
            self.end_feed(None)
            return MontyComplete(payload)
        if kind == "failed":
            self.end_feed(payload)
            raise _runtime_error(payload)
        return _snapshot_from_park(self, driver, payload)

    # -- answering for ``resume_auto`` ----------------------------------------------------------
    def auto_call(self, request: ParkRequest) -> Any:
        """Resolve a parked call through the feed's ``external_lookup``, as ``feed_run`` would."""
        func = self.lookup.get(request.function_name or "")
        if func is None or not callable(func):
            return UNHANDLED
        try:
            result = func(*request.args, **request.kwargs)
        except Exception as exc:
            return CallAnswer(error=exc)
        # An awaitable result is an async external call: it crosses as the future it is.
        return CallAnswer(value=result)

    def auto_lookup(self, name: str) -> Any:
        """Resolve a parked name lookup, leaving a name the host does not know undefined."""
        return (
            LookupAnswer(False)
            if name not in self.lookup
            else LookupAnswer(True, self.lookup[name])
        )

    # -- dumps ----------------------------------------------------------------------------------
    def pending_payload(self, cursor: _Cursor) -> dict[str, Any]:
        request = cursor.request
        return {
            "kind": _SUSPENDED,
            "version": 1,
            "script_name": self.script_name,
            "feeds": self.feeds,
            "pending": {"kind": request.kind, "name": request.name, "call_id": cursor.call_id},
        }

    def dump_session(self) -> bytes:
        return _serialize({"state": self.session_payload()})

    def session_payload(self) -> dict[str, Any]:
        return {
            "kind": _SESSION,
            "version": 1,
            "script_name": self.script_name,
            "feeds": self.feeds,
        }

    def close(self) -> None:
        if self.driver is not None:
            self.driver.close()
            self.driver = None

    def __repr__(self) -> str:
        return f"<SessionState feeds={len(self.feeds)} suspended={self.driver is not None}>"


def _error_record(error: BaseException) -> dict[str, Any]:
    from pymonty.rt.exceptions import MontyExit

    if isinstance(error, MontyExit):
        return {"type": error.exc_type, "message": error.message() or ""}
    return {"type": type(error).__name__, "message": str(error)}


# -- driving one feed -----------------------------------------------------------------------


def feed_start(session: Any, code: str, **kwargs: Any) -> Any:
    """``MontySession.feed_start``: run one snippet until it needs the host, then hand it back."""
    from pymonty.convert import import_external_table, import_inputs
    from pymonty.parser import parse
    from pymonty.streams import make_sink

    inputs = kwargs.get("inputs")
    external_lookup = kwargs.get("external_lookup")
    if kwargs.get("os") is not None:
        raise NotImplementedError("os= (the host clock and sleep handler) arrives in phase P3")
    filesystem = session._filesystem(kwargs.get("mount"), kwargs.get("cwd"))
    state: SessionState = session._state
    state.ensure_idle()
    state.script_name = session.script_name
    provided = import_inputs(inputs)
    externals = import_external_table(external_lookup)
    session._globals.update(provided)
    program = parse(code, session.script_name)
    interp = session._interpreter(make_sink(kwargs.get("print_callback")), externals)
    interp.host_modules = session.host_modules
    filesystem.begin_feed()
    interp.fs = filesystem
    interp.program = program
    interp.max_depth = min(interp.max_depth, session.limits.max_recursion_depth)
    interp.suspensions_allowed = suspension_limit(session)
    interp.suspension_count = state.suspension_count
    frame = session._module_frame(program, interp)
    journal: list[dict[str, Any]] = []
    state.begin_feed(code, provided, journal)
    state.lookup = externals
    index = len(state.feeds) - 1
    state.register_program(program, index)
    driver = FeedDriver(interp, journal, _filename(index), state.programs)
    state.driver = driver
    session._used = True
    driver.start(partial(_run_body, interp, frame))
    try:
        return state.continue_feed(driver)
    finally:
        state.suspension_count = getattr(interp, "suspension_count", state.suspension_count)


def begin_run(session: Any, code: str, inputs: dict[str, Any], program: Any) -> dict[str, Any]:
    """Record a ``feed_run`` feed so a later ``session.dump()`` can replay it."""
    state: SessionState = session._state
    state.script_name = session.script_name
    journal: list[dict[str, Any]] = []
    state.register_program(program, len(state.feeds))
    return state.begin_feed(code, inputs, journal)


def attach_journal(session: Any, record: dict[str, Any]) -> None:
    """Point the interpreter's journal at the record, so ``feed_run`` records its host calls."""
    interp = session._interp
    if interp is not None:
        interp.host_journal = record["journal"]


def end_run(session: Any, error: BaseException | None) -> None:
    state: SessionState = session._state
    interp = session._interp
    if interp is not None:
        state.suspension_count = getattr(interp, "suspension_count", state.suspension_count)
        interp.host_journal = None
    state.end_feed(error)


DEFAULT_MAX_SUSPENSIONS = 1000


def suspension_limit(session: Any) -> int:
    """The session's ``max_suspensions`` budget, defaulting to the reference's one thousand."""
    value = session.limits.values.get("max_suspensions")
    return DEFAULT_MAX_SUSPENSIONS if value is None else int(value)


def ensure_idle(session: Any) -> None:
    """Refuse a feed while a suspension is live (and after a failed load)."""
    session._state.ensure_idle()


def session_dump(session: Any) -> bytes:
    state: SessionState = session._state
    if state.driver is not None:
        raise RuntimeError(
            "a feed is suspended — dump its snapshot, or resume it before dumping the session"
        )
    return state.dump_session()


def close(session: Any) -> None:
    session._state.close()


# -- restoring ------------------------------------------------------------------------------


def _dump_state(payload: dict[str, Any]) -> dict[str, Any]:
    """The session part of a dump, whichever loader is asked for it."""
    state = payload.get("state")
    if not isinstance(state, dict):
        raise RuntimeError(
            "this dump carries no session state — restore a session or snapshot dump instead"
        )
    return state


def _fresh_check(session: Any) -> SessionState:
    state: SessionState = session._state
    if not state.fresh:
        raise RuntimeError(
            "load_session / load_snapshot is only valid on a fresh session, before any "
            "feed_run / feed_start / load_session / load_snapshot"
        )
    return state


def load_session(session: Any, blob: bytes) -> None:
    """Restore an idle session dump: replay its feeds, then keep feeding."""
    state = _fresh_check(session)
    payload = _dump_state(_envelope(blob))
    if payload.get("kind") != _SESSION:
        raise RuntimeError("this dump is a suspended snapshot — use load_snapshot() to resume it")
    try:
        _restore(session, payload, stop=None)
    except BaseException:
        state.poisoned = True
        raise
    state.fresh = False


def load_snapshot(session: Any, blob: bytes, *, external_lookup: Any = None) -> Any:
    """Restore a suspended dump and return the snapshot to resume.

    Host callables are not part of a dump, so a caller that wants ``resume_auto`` after restoring
    re-supplies them here; plain ``resume`` answers need none.
    """
    from pymonty.convert import import_external_table

    state = _fresh_check(session)
    payload = _dump_state(_envelope(blob))
    if payload.get("kind") != _SUSPENDED:
        raise RuntimeError("this dump is an idle session — use load_session() to restore it")
    pending = payload.get("pending") or {}
    try:
        snapshot = _restore(session, payload, stop=pending)
        state.lookup = import_external_table(external_lookup)
    except BaseException:
        state.poisoned = True
        raise
    state.fresh = False
    return snapshot


def _restore(session: Any, payload: dict[str, Any], stop: dict[str, Any] | None) -> Any:
    """Rebuild a dumped session by replaying its feeds, stopping on the recorded suspension."""
    from pymonty.convert import import_inputs
    from pymonty.parser import parse

    state: SessionState = session._state
    state.script_name = payload.get("script_name", session.script_name)
    session.script_name = state.script_name
    state.feeds = []
    state.driver = None
    session._globals.clear()
    session._globals["__name__"] = "__main__"
    session._interp = None
    records = payload.get("feeds") or []
    if stop is not None and not records:
        raise RuntimeError("this dump carries no suspended feed")
    result: Any = None
    for index, record in enumerate(records):
        inputs = import_inputs(record.get("inputs"))
        session._globals.update(inputs)
        program = parse(record["code"], session.script_name)
        interp = session._interpreter(_silent_sink(), {})
        interp.program = program
        interp.max_depth = min(interp.max_depth, session.limits.max_recursion_depth)
        interp.suspensions_allowed = suspension_limit(session)
        interp.suspension_count = state.suspension_count
        frame = session._module_frame(program, interp)
        journal: list[dict[str, Any]] = []
        state.begin_feed(record["code"], inputs, journal)
        state.register_program(program, index)
        driver = FeedDriver(interp, journal, _filename(index), state.programs)
        state.driver = driver
        final = index == len(records) - 1 and stop is not None
        driver.start(partial(_run_body, interp, frame))
        while True:
            kind, body = driver.next_event()
            if kind != "parked":
                state.end_feed(None if kind == "complete" else body)
                if kind == "failed":
                    recorded_error = record.get("error")
                    if recorded_error is not None and _same_error(body, recorded_error):
                        # The recorded feed failed the same way, so the replay caught up with it.
                        break
                    raise _runtime_error(body)
                if final:
                    raise RuntimeError(
                        "the dump cannot be replayed: the feed finished before reaching the "
                        f"suspended {stop.get('kind')} {stop.get('name')!r}"
                    )
                break
            recorded = record["journal"]
            answered = len(journal)
            if answered < len(recorded):
                expected = recorded[answered]
                _check_same_park(body, expected)
                driver.answer(journal_answer(expected))
                continue
            if final:
                if body.kind != stop.get("kind") or body.name != stop.get("name"):
                    raise RuntimeError(
                        "the dump cannot be replayed: the feed parked at "
                        f"{body.kind} {body.name!r}, not {stop.get('kind')} {stop.get('name')!r}"
                    )
                result = _snapshot_from_park(
                    state, driver, body, call_id=int(stop.get("call_id") or 0) or None
                )
                break
            raise RuntimeError(
                f"the dump cannot be replayed: {body.kind} {body.name!r} has no recorded answer"
            )
        state.suspension_count = getattr(interp, "suspension_count", state.suspension_count)
    return result


def _same_error(error: BaseException, recorded: dict[str, Any]) -> bool:
    """Whether a replayed feed failed the way the dump recorded it."""
    return _error_record(error)["type"] == recorded.get("type")


def _check_same_park(request: ParkRequest, recorded: dict[str, Any]) -> None:
    """Refuse a replay whose feed diverges from the recorded one (a corrupted or foreign dump)."""
    if recorded.get("kind") != request.kind:
        raise RuntimeError(
            f"the dump cannot be replayed: expected a {recorded.get('kind')} suspension, "
            f"reached {request.kind}"
        )
    expected = recorded.get("function_name") or recorded.get("variable_name")
    if expected != request.name:
        raise RuntimeError(
            f"the dump cannot be replayed: expected {expected!r}, reached {request.name!r}"
        )


__all__ = [
    "FORMAT",
    "AsyncFunctionSnapshot",
    "AsyncFutureSnapshot",
    "AsyncNameLookupSnapshot",
    "FunctionSnapshot",
    "FutureSnapshot",
    "MontyComplete",
    "NameLookupSnapshot",
    "SessionState",
]
