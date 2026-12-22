"""The public API: ``Monty`` (a pool), ``MontySession`` (one sandbox) and ``MontyComplete``.

The shapes match ``pydantic_monty`` so that ``import sandbox as pydantic_monty`` runs Monty's own
test suite:
with Monty() as pool: with pool.checkout() as session: session.feed_run('1 + 2')
``Monty`` is a pool in the reference implementation, which runs each session in a worker
subprocess. This port has no subprocess and no pool: workers exist there for crash isolation, which
a pure-Python evaluator cannot provide anyway, so checkout is a plain object and the pool kwargs
are accepted and ignored.
"""

from __future__ import annotations

import contextlib
import sys
from typing import Any

from sandbox.convert import export_value, import_external_table, import_inputs
from sandbox.errors import MontyConversionError, MontyError, MontyRuntimeError, frames_from_entries
from sandbox.limits import LimitConfig
from sandbox.parser import parse
from sandbox.streams import make_sink

_POOL_KWARGS = (
    "binary_path",
    "min_processes",
    "max_processes",
    "checkout_timeout",
    "request_timeout",
    "execution_clock",
    "max_checkouts_per_worker",
    "feed_duration_limit_grace",
    "turn_duration_limit_grace",
    "pre_warm",
)


class Monty:
    """A sandbox pool. Usable as a context manager; ``checkout()`` opens one session."""

    def __init__(self, **kwargs: Any) -> None:
        for key in kwargs:
            if key not in _POOL_KWARGS:
                raise TypeError(f"Monty() got an unexpected keyword argument {key!r}")
        self.config = dict(kwargs)
        self._entered = False
        self._closed = False

    def __enter__(self) -> Monty:
        self._entered = True
        return self

    def __exit__(self, *args: Any) -> bool:
        del args
        self._closed = True
        return False

    def checkout(
        self,
        *,
        script_name: str = "main.py",
        import_prelude: bool = True,
        limits: Any = None,
        type_check: bool = False,
        type_check_stubs: Any = None,
        type_check_format: Any = None,
        type_check_color: bool = False,
        assert_message_annotations: bool = True,
        print_flush_interval: Any = None,
        os_policy: Any = None,
        external_modules: Any = None,
        timezone: Any = None,
        allow_host_modules: bool = False,
    ) -> MontySession:
        del import_prelude, print_flush_interval
        extra = type_check_stubs is not None or type_check_format is not None or type_check_color
        if extra and not type_check:
            raise TypeError("type_check_* options require type_check=True")
        if not type_check and type_check_format is not None:
            raise TypeError("type_check_* options require type_check=True")
        zone = _checkout_timezone(timezone, os_policy)
        environment = _checkout_environ(os_policy)
        # A session without `external_modules` still searches module files, so the store exists
        # either way; it simply has no host modules in it.
        module_store = import_module_store(external_modules)
        del assert_message_annotations
        session = MontySession(
            script_name=script_name,
            limits=LimitConfig.from_mapping(limits),
            timezone=zone,
            allow_host_modules=bool(allow_host_modules),
        )
        session.host_modules = module_store
        session.environment = environment
        if type_check:
            session.type_checker = _make_checker(
                script_name,
                type_check_format,
                type_check_color,
                allow_host_modules=bool(allow_host_modules),
            )
            session.type_check_stubs = type_check_stubs
        return session


def import_module_store(entries: Any) -> Any:
    """``external_modules`` as the store the import gate reads."""
    from sandbox.rt.hostmodules import ModuleStore

    return ModuleStore(entries)


def _checkout_format(value: Any) -> str:
    """Validate ``type_check_format`` the way the reference's worker does."""
    from sandbox.checking import FORMATS

    if value is None:
        return "full"
    if not isinstance(value, str):
        raise TypeError("type_check_format must be a str")
    if value not in FORMATS:
        raise ValueError(
            f"unknown type check format {value!r}, expected one of: {', '.join(FORMATS)}"
        )
    return value


def _make_checker(
    script_name: str, format: Any, color: Any, *, allow_host_modules: bool = False
) -> Any:
    from sandbox.checking import TypeChecker

    return TypeChecker(
        script_name,
        format=_checkout_format(format),
        color=bool(color),
        allow_host_modules=allow_host_modules,
    )


#: The ``os_policy`` keys this port honours; the rest still belong to phase P3.
_OS_POLICY_KEYS = ("environ", "timezone")


def _checkout_environ(os_policy: Any) -> dict[str, str]:
    """``checkout(os_policy={'environ': {...}})``: what ``os.environ`` will show.

    The reference asks the host for the whole environment when ``os.environ`` is read
    (``OsFunctionCall::GetEnviron``), so the grant is a plain ``str``-to-``str`` mapping.
    """
    if os_policy is None:
        return {}
    environment = os_policy.get("environ")
    if environment is None:
        return {}
    if not isinstance(environment, dict):
        raise TypeError("os_policy['environ'] must be a mapping")
    return dict(environment)


def _feed_environ(os: Any) -> dict[str, str]:
    """``feed_run(os=…)``: one feed's environment, the per-feed twin of ``os_policy``."""
    if not isinstance(os, dict):
        raise TypeError("os= must be a mapping")
    extra = [key for key in os if key != "environ"]
    if extra:
        raise NotImplementedError(
            f"os[{extra[0]!r}] is the host clock and sleep handler, which arrives in phase P3"
        )
    return _checkout_environ(os)


def _checkout_timezone(timezone: Any, os_policy: Any) -> Any:
    """The zone ``checkout()`` carries, from ``timezone=`` or ``os_policy['timezone']``.

    ``datetime.md`` refuses an unknown name when the session is checked out, so the resolution
    happens here, before a session exists.
    """
    if os_policy is not None:
        if not isinstance(os_policy, dict):
            raise TypeError("os_policy must be a mapping")
        extra = [key for key in os_policy if key not in _OS_POLICY_KEYS]
        if extra:
            raise NotImplementedError(
                f"os_policy[{extra[0]!r}] is part of phase P3 (the sandbox clock); "
                "only 'environ' and 'timezone' are honoured so far"
            )
        if timezone is None:
            timezone = os_policy.get("timezone")
    return _resolve_session_zone(timezone)


#: Largest allowed fixed-offset timezone, in seconds (24h - 1s).
_MAX_TIMEZONE_OFFSET = 86_399


def _resolve_session_zone(value: Any) -> Any:
    """Validate ``checkout(timezone=...)``: ``None`` for UTC, an IANA name, or an offset pair."""
    if value is None or value == "utc" or value == "UTC":
        return None
    if isinstance(value, str):
        try:
            import zoneinfo

            zoneinfo.ZoneInfo(value)
        except (KeyError, ValueError, OSError) as exc:
            raise ValueError(f"unknown timezone {value!r}") from exc
        return value
    if isinstance(value, dict):
        offset = value.get("offset_seconds")
        name = value.get("name")
        if not isinstance(offset, int) or isinstance(offset, bool):
            raise TypeError("timezone offset_seconds must be an int")
        if name is not None and not isinstance(name, str):
            raise TypeError("timezone name must be a str")
        if not -_MAX_TIMEZONE_OFFSET <= offset <= _MAX_TIMEZONE_OFFSET:
            raise ValueError(
                f"timezone offset_seconds must be within {-_MAX_TIMEZONE_OFFSET}..="
                f"{_MAX_TIMEZONE_OFFSET}, got {offset}"
            )
        extra = set(value) - {"offset_seconds", "name"}
        if extra:
            raise TypeError(f"timezone has no key {sorted(extra)[0]!r}")
        return (offset, name)
    raise TypeError(
        "timezone must be 'utc', an IANA zone name or {'offset_seconds': int, 'name': str}"
    )


#: Host Python frames a nested sandbox call costs, measured against the walker (see tests).
_HOST_FRAMES_PER_CALL = 14

#: A ceiling past this risks the host's own C stack, so the sandbox ceiling stays authoritative.
_HOST_LIMIT_CAP = 20_000


@contextlib.contextmanager
def _sandbox_stack(ceiling: int) -> Any:
    """Give the host enough stack to carry the sandbox's own recursion ceiling.

    A snippet's ``RecursionError`` must come from the sandbox ceiling, not from the host running
    out of stack a fifth of the way there, so the host limit is raised for the duration of a feed
    and restored afterwards.
    """
    wanted = min(_HOST_LIMIT_CAP, ceiling * _HOST_FRAMES_PER_CALL + 400)
    previous = sys.getrecursionlimit()
    if wanted > previous:
        sys.setrecursionlimit(wanted)
    try:
        yield
    finally:
        if wanted > previous:
            sys.setrecursionlimit(previous)


class MontySession:
    """One sandbox: globals persist across ``feed_run`` calls, like a REPL."""

    def __init__(
        self,
        *,
        script_name: str = "main.py",
        limits: LimitConfig | None = None,
        timezone: Any = None,
        allow_host_modules: bool = False,
    ) -> None:
        from sandbox.snapshots import SessionState

        self.script_name = script_name
        self.limits = limits or LimitConfig()
        self.timezone = timezone
        self.allow_host_modules = allow_host_modules
        self._globals: dict[str, Any] = {"__name__": "__main__"}
        self._interp: Any = None
        self._sink: Any = None
        self._used = False
        self._state = SessionState(script_name)
        # ``checkout(type_check=True)`` installs a checker; every other session has none.
        self.type_checker: Any = None
        self.type_check_stubs: Any = None
        # ``checkout(external_modules=...)`` installs the session's host modules; a session
        # without them answers every unknown import itself.
        self.host_modules: Any = None
        # ``checkout(os_policy={'environ': ...})`` installs the session's environment, which
        # ``os.environ`` and ``os.getenv`` read.
        self.environment: dict[str, str] = {}

    def __enter__(self) -> MontySession:
        return self

    def __exit__(self, *args: Any) -> bool:
        del args
        self.close()
        return False

    def close(self) -> None:
        """Release the session: a parked generator or feed thread is unparked so it can unwind."""
        try:
            from sandbox.snapshots import close

            close(self)
            if self._interp is not None:
                self._interp.close_generators()
        except ImportError:  # pragma: no cover - interpreter shutdown, nothing left to release
            pass

    def __del__(self) -> None:
        self.close()

    # -- running
    def feed_run(
        self,
        code: str,
        *,
        inputs: dict[str, Any] | None = None,
        external_lookup: dict[str, Any] | None = None,
        print_callback: Any = None,
        mount: Any = None,
        cwd: str | None = None,
        os: Any = None,
        skip_type_check: bool = False,
    ) -> Any:
        """Run one snippet and return its final value."""
        from sandbox.snapshots import (
            attach_journal,
            begin_run,
            end_run,
            ensure_idle,
            suspension_limit,
        )

        ensure_idle(self)
        if self.type_checker is not None and not skip_type_check:
            self._type_check(code)
        feed_environ = None if os is None else _feed_environ(os)
        filesystem = self._filesystem(mount, cwd)
        provided = import_inputs(inputs)
        externals = import_external_table(external_lookup)
        self._globals.update(provided)
        program = parse(code, self.script_name)
        interp = self._interpreter(make_sink(print_callback), externals)
        interp.host_modules = self.host_modules
        # `__file__` is the script under the session's working directory, fixed for the module
        # (module__dunders.md), so a later feed's `chdir` does not move it.
        setattr(interp, "script_name", self.script_name)  # noqa: B010 - per-session, for `sys.argv`
        cwd = filesystem.getcwd()
        self._globals.setdefault("__file__", f"{cwd.rstrip('/')}/{self.script_name}")
        # A mount belongs to the feed it was passed to, so the session's own table comes back
        # afterwards; a feed with neither mount nor cwd runs on the session's table.
        mounted = mount is not None or cwd is not None
        session_fs = getattr(interp, "fs", None)
        # A feed's environment, like its mounts, belongs to that feed alone.
        session_environ = getattr(interp, "environ", None)
        if feed_environ is not None:
            interp.environ = dict(feed_environ)
            # `os.environ` is a snapshot taken when `os` is built, so a changed environment
            # must rebuild the module rather than leave the previous copy cached.
            interp._modules.pop("os", None)
        filesystem.begin_feed()
        interp.fs = filesystem
        interp.program = program
        # ``sys.setrecursionlimit`` lowers the ceiling for the session, not for a single feed.
        interp.max_depth = min(interp.max_depth, self.limits.max_recursion_depth)
        interp.suspensions_allowed = suspension_limit(self)
        interp.suspension_count = self._state.suspension_count
        frame = self._module_frame(program, interp)
        record = begin_run(self, code, provided, program)
        attach_journal(self, record)
        self._used = True
        try:
            with _sandbox_stack(interp.max_depth):
                value = interp.run_module(frame)
        except MontyRuntimeError:
            end_run(self, None)
            raise
        except BaseException as exc:
            end_run(self, exc)
            raise _runtime_error(exc) from None
        finally:
            if mounted:
                interp.fs = session_fs
            if feed_environ is not None:
                interp.environ = session_environ
                interp._modules.pop("os", None)
        end_run(self, None)
        if self.type_checker is not None:
            self.type_checker.remember(code)
        return export_value(value)

    def _type_check(self, code: str) -> None:
        """Refuse a snippet the check pass rejects, before any of it runs."""
        from sandbox.checking import render
        from sandbox.errors import MontyTypingError

        checker = self.type_checker
        diagnostics = checker.check(
            code, script_name=self.script_name, stubs=self.type_check_stubs
        )
        if not diagnostics:
            return
        # Diagnostics are reported against this snippet alone, whatever context was checked
        # with it (the reference adjusts its offsets back for the same reason).
        rendered = render(diagnostics, code, self.script_name, checker.format)
        if checker.color:
            rendered = _colourize(rendered)
        raise MontyTypingError(rendered)

    def feed_start(self, code: str, **kwargs: Any) -> Any:
        """Run one snippet until it suspends on the host, then return that suspension."""
        from sandbox.snapshots import feed_start

        return feed_start(self, code, **kwargs)

    def load_session(self, state: bytes, **kwargs: Any) -> None:
        from sandbox.snapshots import load_session

        if kwargs:
            raise TypeError(
                f"load_session() got an unexpected keyword argument {next(iter(kwargs))!r}"
            )
        load_session(self, state)

    def load_snapshot(self, state: bytes, **kwargs: Any) -> Any:
        from sandbox.snapshots import load_snapshot

        return load_snapshot(self, state, **kwargs)

    def dump(self) -> bytes:
        from sandbox.snapshots import session_dump

        return session_dump(self)

    def install_dependencies(self, requirements: list[str]) -> None:
        del requirements
        raise NotImplementedError("installing dependencies is not supported by sandbox")

    @property
    def worker_pid(self) -> int | None:
        return None

    # -- internals
    def _filesystem(self, mount: Any, cwd: str | None) -> Any:
        """This feed's mount table: the mounts it was handed, else the session's own.

        Mounts are per feed, as the reference's are, so a feed that passes one starts from a
        fresh table (and, for an overlay mount, a fresh overlay).
        """
        from sandbox.rt.fs import VirtualFS

        if mount is None and cwd is None:
            current = None if self._interp is None else getattr(self._interp, "fs", None)
            return current if current is not None else VirtualFS()
        return VirtualFS(mount, cwd)

    def _interpreter(self, sink: Any, externals: dict[str, Any]) -> Any:
        from sandbox.rt.interpreter import Interpreter

        if self._interp is None:
            self._interp = Interpreter(
                None, sink, externals, limits=self.limits, session_zone=self.timezone
            )
            setattr(self._interp, "environ", dict(self.environment))  # noqa: B010 - runtime grant
            setattr(self._interp, "script_name", self.script_name)  # noqa: B010 - runtime grant
        else:
            self._interp.sink = sink
            self._interp.external_lookup = externals
        setattr(self._interp, "allow_host_modules", self.allow_host_modules)  # noqa: B010
        self._sink = sink
        return self._interp

    def _module_frame(self, program: Any, interp: Any) -> Any:
        from sandbox.rt.frame import Frame

        return Frame("<module>", program.scope, self._globals, self._globals, None, interp)


_COLOURS = {"error": "\x1b[1;31m", "warning": "\x1b[1;33m", "info": "\x1b[1;34m"}
_DIM = "\x1b[2m"
_RESET = "\x1b[0m"


def _colourize(rendered: str) -> str:
    """``type_check_color=True``: ty colours the severity, the location and the underlines."""
    out = []
    for line in rendered.splitlines(keepends=True):
        body = line.rstrip("\n")
        newline = "\n" if line.endswith("\n") else ""
        out.append(f"{_colourize_line(body)}{newline}")
    return "".join(out)


def _colourize_line(body: str) -> str:
    for severity, colour in _COLOURS.items():
        token = f"{severity}["
        if token in body:
            head, _, tail = body.partition(token)
            prefix = f"{_DIM}{head}{_RESET}" if head else ""
            return f"{prefix}{colour}{token}{_RESET}{tail}"
    content = body.split(" | ", 1)[-1]
    if content and set(content.strip()) <= set("^-| "):
        return f"{_COLOURS['error']}{body}{_RESET}"
    return body


def _runtime_error(exc: BaseException) -> MontyError:
    from sandbox.rt.exceptions import MontyExit

    if isinstance(exc, MontyExit):
        return MontyRuntimeError(
            exc.exc_type, exc.message(), frames=frames_from_entries(exc.entries), value=exc.value
        )
    if isinstance(exc, MontyConversionError | MontyRuntimeError):
        return exc
    name = type(exc).__name__
    return MontyRuntimeError(name, str(exc) or None, value=exc)
