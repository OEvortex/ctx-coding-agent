"""Structured execution results and diagnostics, like Code Mode's Result shape.

``Sandbox.run`` keeps raising exceptions for callers that want them; ``Sandbox.execute``
returns a plain result object with an ok flag, the value (or diagnostic), captured logs and
the admitted tool calls, so a host can render failures without parsing strings.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ctx.code.tools.repl.sandbox.errors import (
    SandboxError,
    SandboxLimitError,
    SandboxRuntimeError,
    SandboxSyntaxError,
)


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """One non-fatal or fatal problem, with a Code Mode-style kind."""

    kind: str
    message: str
    line: int = 0
    column: int = 0

    def __str__(self) -> str:
        where = f" at line {self.line}" if self.line else ""
        return f"{self.kind}{where}: {self.message}"


@dataclass(slots=True)
class ExecutionResult:
    """The outcome of one program, success or failure."""

    ok: bool
    value: Any = None
    error: Diagnostic | None = None
    logs: str = ""
    warnings: list[Diagnostic] = field(default_factory=list)
    tool_calls: tuple[Any, ...] = ()
    truncated: bool = False


def diagnostic_for(exc: BaseException) -> Diagnostic:
    """Map a sandbox exception to a stable diagnostic kind."""
    from ctx.code.tools.repl.sandbox.errors import SandboxTimeout

    if isinstance(exc, SandboxSyntaxError):
        return Diagnostic("UnsupportedSyntax", exc.message, exc.line)
    if isinstance(exc, SandboxTimeout):
        return Diagnostic("TimeoutExceeded", exc.message)
    if isinstance(exc, SandboxLimitError):
        message = exc.message
        if "tool call limit" in message:
            return Diagnostic("ToolCallLimitExceeded", message)
        if "output" in message:
            return Diagnostic("Truncated", message)
        return Diagnostic("ExecutionFailure", f"{exc.exc_type}: {message}")
    if isinstance(exc, SandboxRuntimeError):
        if exc.exc_type in ("TimeoutError", "SystemExit"):
            return Diagnostic("ExecutionFailure", f"{exc.exc_type}: {exc.message}")
        kind = "ExecutionFailure"
        if exc.exc_type in ("PermissionError", "ToolFailure"):
            kind = "ToolFailure"
        return Diagnostic(kind, f"{exc.exc_type}: {exc.message}")
    if isinstance(exc, SandboxError):
        return Diagnostic("ExecutionFailure", str(exc))
    return Diagnostic("ExecutionFailure", f"{type(exc).__name__}: {exc}")


__all__ = ["Diagnostic", "ExecutionResult", "diagnostic_for"]
