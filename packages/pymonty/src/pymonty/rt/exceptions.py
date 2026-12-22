"""The sandbox's exception machinery.

Sandbox exception *values* are ordinary Python exception instances drawn from a fixed class table
(there are no user-defined exception classes, matching ``docs/limitations/exceptions.md``). They
travel through the evaluator inside a :class:`MontyExit`, which also collects the traceback entries
as it unwinds — CPython's raise mechanics are never used for sandbox exceptions, so a snippet can
neither forge host tracebacks nor observe host frames.
"""

from __future__ import annotations

from typing import Any

from pymonty.errors import TracebackEntry


class FrozenInstanceError(AttributeError):
    """``dataclasses.FrozenInstanceError``: raised on assignment to a frozen dataclass."""


class NotAnExceptionTypeError(TypeError):  # pragma: no cover - internal guard
    pass


#: Sandbox exception name -> native class: the whole hierarchy the subset exposes.
EXCEPTION_CLASSES: dict[str, type[BaseException]] = {
    "BaseException": BaseException,
    "Exception": Exception,
    "SystemExit": SystemExit,
    "KeyboardInterrupt": KeyboardInterrupt,
    "GeneratorExit": GeneratorExit,
    "ArithmeticError": ArithmeticError,
    "FloatingPointError": FloatingPointError,
    "OverflowError": OverflowError,
    "ZeroDivisionError": ZeroDivisionError,
    "AssertionError": AssertionError,
    "AttributeError": AttributeError,
    "BufferError": BufferError,
    "EOFError": EOFError,
    "ImportError": ImportError,
    "ModuleNotFoundError": ModuleNotFoundError,
    "LookupError": LookupError,
    "IndexError": IndexError,
    "KeyError": KeyError,
    "MemoryError": MemoryError,
    "NameError": NameError,
    "UnboundLocalError": UnboundLocalError,
    "NotImplementedError": NotImplementedError,
    "OSError": OSError,
    "IOError": OSError,
    "EnvironmentError": OSError,
    "FileNotFoundError": FileNotFoundError,
    "FileExistsError": FileExistsError,
    "IsADirectoryError": IsADirectoryError,
    "NotADirectoryError": NotADirectoryError,
    "PermissionError": PermissionError,
    "BlockingIOError": BlockingIOError,
    "TimeoutError": TimeoutError,
    "RecursionError": RecursionError,
    "ReferenceError": ReferenceError,
    "RuntimeError": RuntimeError,
    "StopAsyncIteration": StopAsyncIteration,
    "StopIteration": StopIteration,
    "SyntaxError": SyntaxError,
    "IndentationError": IndentationError,
    "SystemError": SystemError,
    "TabError": TabError,
    "TypeError": TypeError,
    "UnicodeError": UnicodeError,
    "UnicodeDecodeError": UnicodeDecodeError,
    "UnicodeEncodeError": UnicodeEncodeError,
    "ValueError": ValueError,
    "FrozenInstanceError": FrozenInstanceError,
}

_HIDDEN = frozenset({"IOError", "EnvironmentError"})


def exc_class(name: str) -> type[BaseException]:
    """The native class behind a sandbox exception name."""
    try:
        return EXCEPTION_CLASSES[name]
    except KeyError:
        raise NotAnExceptionTypeError(f"{name} is not an exception class") from None


def native_exception(exc_type: str, message: str | None) -> BaseException:
    """Build a native exception instance for ``exc_type``/``message``."""
    cls = EXCEPTION_CLASSES.get(exc_type, Exception)
    if message is None:
        return cls()
    return cls(message)


_BY_CLASS: dict[type[BaseException], str] = {}
for _name, _cls in EXCEPTION_CLASSES.items():
    if _name not in _HIDDEN:
        _BY_CLASS.setdefault(_cls, _name)


#: Host exceptions a module exposes under a sandbox name of their own. ``ValueError`` subclasses
#: like ``StatisticsError`` and the ``decimal`` signals must keep their names, not their base's.
_NAMED_CLASSES: dict[type[BaseException], str] = {}


def register_exception_class(name: str, cls: type[BaseException]) -> None:
    """Teach ``name_of`` the sandbox name of a module's exception class."""
    _NAMED_CLASSES.setdefault(cls, name)


def name_of(exc: BaseException) -> str:
    """The sandbox name of a native exception instance.

    A module's own exception class keeps its name even when it derives from a builtin one, which is
    what CPython reports: ``statistics.StatisticsError`` and the ``decimal`` signals must not be
    flattened to the ``ValueError`` or ``ArithmeticError`` they inherit from.
    """
    cls = type(exc)
    named = _NAMED_CLASSES.get(cls)
    if named is not None:
        return named
    direct = _BY_CLASS.get(cls)
    if direct is not None:
        return direct
    if cls.__name__ in EXCEPTION_CLASSES:
        return cls.__name__
    return cls.__name__


class MontyExit(BaseException):
    """A sandbox exception propagating through the evaluator.

    ``entries`` holds traceback frames innermost-first; each function boundary appends the caller's
    frame, and the public error reverses them. ``uncatchable`` marks a terminal resource error
    (memory, time, suspensions): ``docs/resource-limits.md`` promises sandbox code cannot
    intercept one, so ``except`` handlers, ``with`` suppression and ``finally`` blocks are all
    skipped and the snippet ends with it.
    """

    __slots__ = ("cause", "entries", "uncatchable", "value")

    def __init__(
        self,
        value: BaseException,
        entries: list[TracebackEntry] | None = None,
        cause: MontyExit | None = None,
        *,
        uncatchable: bool = False,
    ) -> None:
        super().__init__(value)
        self.value = value
        self.entries = entries or []
        self.cause = cause
        self.uncatchable = uncatchable

    @property
    def exc_type(self) -> str:
        return name_of(self.value)

    def message(self) -> str | None:
        value = self.value
        if isinstance(value, KeyError):
            # The reference reports a key error's message as the key itself, not ``str()``'s
            # repr of it (``# Raise=KeyError('missing')`` reads ``KeyError: missing``).
            if len(value.args) == 1:
                return str(value.args[0])
            return str(value)
        text = str(value)
        return text or None

    def add_entry(self, entry: TracebackEntry) -> None:
        self.entries.append(entry)


class ReturnSignal(BaseException):
    """``return`` unwinding out of a function body."""

    __slots__ = ("value",)

    def __init__(self, value: Any) -> None:
        super().__init__(value)
        self.value = value


class BreakSignal(BaseException):
    """``break`` unwinding out of a loop body."""

    __slots__ = ()


class ContinueSignal(BaseException):
    """``continue`` unwinding out of a loop body."""

    __slots__ = ()


class GeneratorExitSignal(BaseException):
    """``close()`` asking a generator to unwind at its paused ``yield``."""

    __slots__ = ()


def is_control_flow(exc: BaseException) -> bool:
    return isinstance(
        exc, MontyExit | ReturnSignal | BreakSignal | ContinueSignal | GeneratorExitSignal
    )


def from_native(exc: Exception) -> MontyExit:
    """Convert a native exception raised by a host operation into a sandbox exception."""
    if isinstance(exc, MontyExit):  # pragma: no cover - guarded by callers
        return exc
    return MontyExit(exc)
