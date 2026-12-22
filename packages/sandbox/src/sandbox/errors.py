"""Public and internal error types.

Two layers: :class:`SyntaxIssue` is raised by the lexer/parser and turned into a
:class:`SandboxSyntaxError`; everything a snippet does wrong at run time becomes a
:class:`SandboxRuntimeError` carrying the simulated exception type, its message and where it
happened. Snippet-level exceptions are raised internally as :class:`Raised`.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class SandboxError(Exception):
    """Base class for every error the sandbox reports."""


class SandboxSyntaxError(SandboxError):
    def __init__(self, message: str, line: int = 0) -> None:
        self.message = message
        self.line = line
        super().__init__(f"line {line}: {message}" if line else message)


@dataclass(slots=True)
class Frame:
    function: str
    line: int

    def __str__(self) -> str:
        return f'  File "<sandbox>", line {self.line}, in {self.function}'


class SandboxRuntimeError(SandboxError):
    """An exception raised by sandboxed code, with its simulated type and traceback."""

    def __init__(
        self, exc_type: str, message: str, line: int = 0, frames: list[Frame] | None = None
    ) -> None:
        self.exc_type = exc_type
        self.message = message
        self.line = line
        self.frames = frames or []
        super().__init__(self.format())

    def format(self) -> str:
        head = f"{self.exc_type}: {self.message}" if self.message else self.exc_type
        if not self.frames:
            return head
        body = "\n".join(str(frame) for frame in self.frames)
        return f"{body}\n{head}"


class SandboxLimitError(SandboxRuntimeError):
    """A budget was exhausted: steps, tool calls, output bytes or recursion depth."""


class SandboxTimeout(SandboxLimitError):
    """The wall clock budget for one run ran out."""


class SyntaxIssue(Exception):
    """Internal: a lexer/parser problem, converted to SandboxSyntaxError at the boundary."""

    def __init__(self, message: str, line: int = 0) -> None:
        super().__init__(message)
        self.message = message
        self.line = line


@dataclass(slots=True)
class Raised(Exception):
    """Internal: a snippet-visible exception travelling through the interpreter."""

    exc_type: str
    message: str
    value: object = None
    frames: list[Frame] = field(default_factory=list)

    def __str__(self) -> str:
        return f"{self.exc_type}: {self.message}" if self.message else self.exc_type
