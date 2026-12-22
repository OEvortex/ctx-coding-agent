"""The public API: ``Monty`` (a pool), ``MontySession`` (one sandbox) and ``MontyComplete``.

The shapes match ``pydantic_monty`` so that ``import pymonty as pydantic_monty`` runs Monty's own
test suite:
with Monty() as pool: with pool.checkout() as session: session.feed_run('1 + 2')
``Monty`` is a pool in the reference implementation, which runs each session in a worker
subprocess. This port has no subprocess and no pool: workers exist there for crash isolation, which
a pure-Python evaluator cannot provide anyway, so checkout is a plain object and the pool kwargs
are accepted and ignored.
"""

from __future__ import annotations

from typing import Any

from pymonty.convert import export_value, import_external_table, import_inputs
from pymonty.errors import MontyConversionError, MontyError, MontyRuntimeError, frames_from_entries
from pymonty.limits import LimitConfig
from pymonty.parser import parse
from pymonty.streams import make_sink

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
    ) -> MontySession:
        del import_prelude, print_flush_interval
        if type_check:
            from pymonty.errors import MontyTypingError

            raise MontyTypingError("type checking is implemented in phase P4")
        if type_check_stubs is not None or type_check_format is not None or type_check_color:
            raise TypeError("type_check_* options require type_check=True")
        if os_policy is not None:
            raise NotImplementedError(
                "os_policy is part of phase P3 (sandbox boundaries); the sandbox has no clock yet"
            )
        if external_modules is not None:
            raise NotImplementedError("external_modules is part of phase P3 (host modules)")
        del assert_message_annotations
        return MontySession(script_name=script_name, limits=LimitConfig.from_mapping(limits))


class MontySession:
    """One sandbox: globals persist across ``feed_run`` calls, like a REPL."""

    def __init__(self, *, script_name: str = "main.py", limits: LimitConfig | None = None) -> None:
        self.script_name = script_name
        self.limits = limits or LimitConfig()
        self._globals: dict[str, Any] = {"__name__": "__main__"}
        self._interp: Any = None
        self._sink: Any = None
        self._used = False

    def __enter__(self) -> MontySession:
        return self

    def __exit__(self, *args: Any) -> bool:
        del args
        self.close()
        return False

    def close(self) -> None:
        """Release the session: a live generator parks its thread until it is closed."""
        if self._interp is not None:
            self._interp.close_generators()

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
        del skip_type_check
        self._reject_unsupported(mount, cwd, os)
        provided = import_inputs(inputs)
        externals = import_external_table(external_lookup)
        self._globals.update(provided)
        program = parse(code, self.script_name)
        interp = self._interpreter(make_sink(print_callback), externals)
        interp.program = program
        interp.max_depth = self.limits.max_recursion_depth
        frame = self._module_frame(program, interp)
        self._used = True
        try:
            value = interp.run_module(frame)
        except MontyRuntimeError:
            raise
        except BaseException as exc:
            raise _runtime_error(exc) from None
        return export_value(value)

    def feed_start(self, code: str, **kwargs: Any) -> Any:
        del code, kwargs
        raise NotImplementedError(
            "feed_start and the suspend/resume snapshot protocol are phase P3 "
            "(sandbox boundaries: host pause/resume); feed_run works today"
        )

    def load_session(self, state: bytes) -> None:
        del state
        raise NotImplementedError("restoring a session dump is phase P3")

    def load_snapshot(self, state: bytes, **kwargs: Any) -> Any:
        del state, kwargs
        raise NotImplementedError("restoring a suspended snapshot is phase P3")

    def dump(self) -> bytes:
        raise NotImplementedError("dumping session state is phase P3")

    def install_dependencies(self, requirements: list[str]) -> None:
        del requirements
        raise NotImplementedError("installing dependencies is not supported by pymonty")

    @property
    def worker_pid(self) -> int | None:
        return None

    # -- internals
    def _reject_unsupported(self, mount: Any, cwd: str | None, os_handler: Any) -> None:
        if mount is not None:
            raise NotImplementedError(
                "mount= needs the virtual filesystem, which arrives in phase P2/P3"
            )
        if cwd is not None:
            raise NotImplementedError("cwd= needs mounts, which arrive in phase P2/P3")
        if os_handler is not None:
            raise NotImplementedError("os= (the host clock and sleep handler) arrives in phase P3")

    def _interpreter(self, sink: Any, externals: dict[str, Any]) -> Any:
        from pymonty.rt.interpreter import Interpreter

        if self._interp is None:
            self._interp = Interpreter(None, sink, externals, limits=self.limits)
        else:
            self._interp.sink = sink
            self._interp.external_lookup = externals
        self._sink = sink
        return self._interp

    def _module_frame(self, program: Any, interp: Any) -> Any:
        from pymonty.rt.frame import Frame

        return Frame("<module>", program.scope, self._globals, self._globals, None, interp)


def _runtime_error(exc: BaseException) -> MontyError:
    from pymonty.rt.exceptions import MontyExit

    if isinstance(exc, MontyExit):
        return MontyRuntimeError(
            exc.exc_type, exc.message(), frames=frames_from_entries(exc.entries), value=exc.value
        )
    if isinstance(exc, MontyConversionError | MontyRuntimeError):
        return exc
    name = type(exc).__name__
    return MontyRuntimeError(name, str(exc) or None, value=exc)
