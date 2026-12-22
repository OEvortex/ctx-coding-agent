"""The exception hierarchy, traceback frames and source ranges of the public API.

Mirrors ``pydantic_monty`` name for name. The hierarchy is::
MontyError(Exception) |-- MontySyntaxError      # invalid syntax, before any code runs |--
MontyRuntimeError     # the snippet failed while running |-- MontyTypingError      # type checking
rejected the snippet (P4) |-- MontyConversionError  # a host value cannot cross into the sandbox
|-- MontyConfigurationError |-- MontyCrashedError, MontyDisconnectError, MontyConnectError,
MontyRefusedError, MontyShutdown   # pool/remote transport (P3/P4)
``display(format=...)`` renders ``"traceback"`` (the default Python-style traceback),
``"type-msg"`` (``ValueError: bad input``) or ``"msg"`` (just the message), matching the Rust
binding.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# The `dict()` accessors below shadow the builtin inside their class bodies, so name the type here.
_Dict = dict

_DISPLAY_FORMATS = ("traceback", "type-msg", "msg")
# Consecutive identical frames are collapsed after this many repeats, as CPython does.
_REPEAT_FRAMES_SHOWN = 3


@dataclass(frozen=True, slots=True)
class SourceRange:
    """Where an expression sits in the source: UTF-8 byte offsets, ``end`` exclusive."""

    filename: str
    start: int
    end: int

    def dict(self) -> _Dict[str, Any]:
        return {"filename": self.filename, "start": self.start, "end": self.end}

    def __repr__(self) -> str:
        return f"SourceRange(filename={self.filename!r}, start={self.start}, end={self.end})"


@dataclass(frozen=True, slots=True)
class Frame:
    """One frame of a Monty traceback: a source location, its function and a source preview."""

    filename: str
    line: int
    column: int
    end_line: int
    end_column: int
    function_name: str | None
    source_line: str | None = None

    def dict(self) -> _Dict[str, Any]:
        return {
            "filename": self.filename,
            "line": self.line,
            "column": self.column,
            "end_line": self.end_line,
            "end_column": self.end_column,
            "function_name": self.function_name,
            "source_line": self.source_line,
        }

    def __repr__(self) -> str:
        func = self.function_name or "<module>"
        return (
            f"Frame(filename={self.filename!r}, line={self.line}, column={self.column}, "
            f"function_name={func!r})"
        )

    def render(self) -> str:
        out = f'  File "{self.filename}", line {self.line}, in {self.function_name or "<module>"}'
        if self.source_line:
            if self.end_line != self.line:
                for block_line in self.source_line.splitlines():
                    out += f"\n    {block_line}"
            else:
                out += f"\n    {self.source_line}"
        return out


def _validate_format(name: str) -> None:
    if name not in _DISPLAY_FORMATS:
        raise ValueError(
            f"Invalid display format: '{name}'. Expected 'traceback', 'type-msg', or 'msg'"
        )


class MontyError(Exception):
    """Base class for every Monty exception; catching it catches anything Monty raises."""

    exc_type: str = "Exception"

    def __init__(self, message: str | None = None, *, frames: list[Frame] | None = None) -> None:
        super().__init__(message)
        self._message = message
        self._frames = list(frames or ())

    @property
    def message(self) -> str | None:
        return self._message

    def exception(self) -> BaseException:
        """Rebuild the sandbox-side exception as a native Python exception object."""
        from sandbox.rt.exceptions import native_exception

        return native_exception(self.exc_type, self._message)

    def traceback(self) -> list[Frame]:
        """The Monty frames, outermost first."""
        return list(self._frames)

    def display(self, format: str = "traceback") -> str:
        _validate_format(format)
        if format == "msg":
            return self._message or ""
        summary = self._summary()
        if format == "type-msg":
            return summary
        return self._render_traceback(summary)

    def _summary(self) -> str:
        if self._message:
            return f"{self.exc_type}: {self._message}"
        return self.exc_type

    def _render_traceback(self, summary: str) -> str:
        if not self._frames:
            return summary
        out = "Traceback (most recent call last):\n"
        index = 0
        frames = self._frames
        while index < len(frames):
            repeat = 1
            while index + repeat < len(frames) and _same_frame(
                frames[index], frames[index + repeat]
            ):
                repeat += 1
            if repeat > _REPEAT_FRAMES_SHOWN:
                for offset in range(_REPEAT_FRAMES_SHOWN):
                    out += frames[index + offset].render() + "\n"
                out += f"  [Previous line repeated {repeat - _REPEAT_FRAMES_SHOWN} more times]\n"
            else:
                for offset in range(repeat):
                    out += frames[index + offset].render() + "\n"
            index += repeat
        return out + summary

    def __str__(self) -> str:
        return self._message or ""

    def __repr__(self) -> str:
        return (
            f"MontyError({self.exc_type}: {self._message})"
            if self._message
            else f"MontyError({self.exc_type})"
        )


def _same_frame(a: Frame, b: Frame) -> bool:
    return a.filename == b.filename and a.line == b.line and a.function_name == b.function_name


class MontySyntaxError(MontyError):
    """Raised when the snippet cannot be parsed (or uses syntax Monty rejects)."""

    exc_type = "SyntaxError"

    def __repr__(self) -> str:
        return f"MontySyntaxError({self._message})" if self._message else "MontySyntaxError()"


class MontyRuntimeError(MontyError):
    """Raised when the snippet fails while running; ``traceback()`` holds the Monty frames."""

    def __init__(
        self,
        exc_type: str,
        message: str | None = None,
        *,
        frames: list[Frame] | None = None,
        value: BaseException | None = None,
    ) -> None:
        super().__init__(message, frames=frames)
        self.exc_type = exc_type
        self._value = value

    def exception(self) -> BaseException:
        if self._value is not None:
            return self._value
        return super().exception()

    def __str__(self) -> str:
        if self._message:
            return f"{self.exc_type}: {self._message}"
        return self.exc_type

    def __repr__(self) -> str:
        if self._message:
            return f"MontyRuntimeError({self.exc_type}: {self._message})"
        return f"MontyRuntimeError({self.exc_type})"


class MontyConversionError(MontyError):
    """A host value could not be converted into a sandbox value."""

    exc_type = "TypeError"

    def __repr__(self) -> str:
        return f"MontyConversionError({self._message or ''})"


class MontyTypingError(MontyError):
    """Type checking rejected the snippet (phase P4)."""

    def __init__(self, rendered: str) -> None:
        super().__init__(rendered)

    def display(self, format: str = "traceback") -> str:
        return self._message or ""

    def __str__(self) -> str:
        return self._message or ""

    def __repr__(self) -> str:
        return f"MontyTypingError({self._message or ''})"


class MontyConfigurationError(MontyError):
    """Invalid pool or session settings."""

    exc_type = "ValueError"

    def __repr__(self) -> str:
        return f"MontyConfigurationError({self._message or ''})"


class MontyCrashedError(MontyError):
    """The sandbox died (pool execution is phase P4)."""

    exc_type = "RuntimeError"

    def __init__(
        self,
        message: str | None = None,
        *,
        timed_out: bool = False,
        exit_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.timed_out = timed_out
        self.exit_status = exit_status

    def __repr__(self) -> str:
        return f"MontyCrashedError({self._message or ''})"


class MontyDisconnectError(MontyError):
    """A remote worker's stream ended (remote transport only, phase P5)."""

    exc_type = "RuntimeError"

    def __init__(
        self,
        message: str | None = None,
        *,
        status_code: str | None = None,
        status_message: str | None = None,
        cause: str | None = None,
        transport_error: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.status_message = status_message
        self.cause = cause
        self.transport_error = transport_error

    def __repr__(self) -> str:
        return f"MontyDisconnectError({self._message or ''})"


class MontyConnectError(MontyError):
    """The remote server could not be reached (remote transport only, phase P5)."""

    exc_type = "RuntimeError"

    def __init__(
        self,
        message: str | None = None,
        *,
        status_code: str | None = None,
        status_message: str | None = None,
        cause: str | None = None,
        transport_error: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.status_message = status_message
        self.cause = cause
        self.transport_error = transport_error

    def __repr__(self) -> str:
        return f"MontyConnectError({self._message or ''})"


class MontyRefusedError(MontyError):
    """The remote server refused to open a session (remote transport only, phase P5)."""

    exc_type = "RuntimeError"

    def __init__(
        self,
        message: str | None = None,
        *,
        status_code: str | None = None,
        status_message: str | None = None,
        cause: str | None = None,
        retryable: bool = False,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.status_message = status_message
        self.cause = cause
        self.retryable = retryable
        self.retry_after = retry_after

    def __repr__(self) -> str:
        return f"MontyRefusedError({self._message or ''})"


class MontyShutdown(MontyError):
    """The remote server is shutting down (remote transport only, phase P5)."""

    exc_type = "RuntimeError"

    def __init__(self, message: str | None = None, *, dump: bytes | None = None) -> None:
        super().__init__(message)
        self.dump = dump

    def __repr__(self) -> str:
        return f"MontyShutdown({self._message or ''})"


@dataclass(slots=True)
class TracebackEntry:
    """A frame captured while a sandbox exception propagated, before it becomes a ``Frame``."""

    function_name: str | None
    filename: str
    line: int
    column: int
    end_line: int
    end_column: int
    source_line: str | None = None
    extra: list[Frame] = field(default_factory=list)


def frames_from_entries(entries: list[TracebackEntry]) -> list[Frame]:
    """Render captured propagation entries (innermost first) as outermost-first frames."""
    out: list[Frame] = []
    for entry in reversed(entries):
        out.append(
            Frame(
                filename=entry.filename,
                line=entry.line,
                column=entry.column,
                end_line=entry.end_line,
                end_column=entry.end_column,
                function_name=entry.function_name,
                source_line=entry.source_line,
            )
        )
    return out
