"""Public and internal error types.

Two layers: :class:`SyntaxIssue` is raised by the lexer/parser and turned into a
:class:`SandboxSyntaxError`; everything a snippet does wrong at run time becomes a
:class:`SandboxRuntimeError` carrying the simulated exception type, its message and where it
happened. Snippet-level exceptions are raised internally as :class:`Raised`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: How many frames a rendered traceback keeps, innermost last.
MAX_TRACEBACK_FRAMES = 12
#: Longest source line rendered in a traceback.
SOURCE_LINE_CHARS = 200


class SandboxError(Exception):
    """Base class for every error the sandbox reports."""


class SandboxSyntaxError(SandboxError):
    def __init__(self, message: str, line: int = 0) -> None:
        self.message = message
        self.line = line
        super().__init__(f"line {line}: {message}" if line else message)

    def format(self, source: str = "") -> str:
        """A Python-looking syntax error, with the offending line and a caret."""
        head = f"SyntaxError: {self.message}" if self.line else self.message
        if not self.line or not source:
            return head
        lines = source.splitlines()
        if self.line > len(lines):
            return head
        text = lines[self.line - 1]
        return (
            f'  File "<sandbox>", line {self.line}\n    {text.strip()}\n    {_caret(text)}\n{head}'
        )


@dataclass(slots=True)
class Frame:
    function: str
    line: int
    cell: int = 0
    col: int = 0
    text: str = ""
    label: str = ""

    @property
    def filename(self) -> str:
        if self.label:
            return f"<{self.label}>"
        return f"<cell:c{self.cell}>" if self.cell else "<sandbox>"

    def __str__(self) -> str:
        return f'  File "{self.filename}", line {self.line}, in {self.function}'


def _caret(text: str, col: int = 0) -> str:
    """A caret under ``col`` and a rough underline of the code that follows it."""
    offset = max(0, min(col, len(text)))
    line = text[offset:]
    stripped = line.lstrip()
    indent = offset + (len(line) - len(stripped))
    width = len(stripped.rstrip()) or 1
    return " " * indent + "^" * min(width, SOURCE_LINE_CHARS)


def render_traceback(frames: list[Frame], head: str, sources: dict[int, str] | None = None) -> str:
    """Render frames oldest-first with source lines and a caret where known."""
    if not frames:
        return head
    lines = ["Traceback (most recent call last):"]
    for frame in frames[-MAX_TRACEBACK_FRAMES:]:
        lines.append(str(frame))
        text = frame.text
        if not text and sources and frame.cell in sources:
            cell_lines = sources[frame.cell].splitlines()
            if 0 < frame.line <= len(cell_lines):
                text = cell_lines[frame.line - 1]
        if text:
            lines.append(f"    {text.strip()[:SOURCE_LINE_CHARS]}")
            lines.append("    " + _caret(text, frame.col))
    lines.append(head)
    return "\n".join(lines)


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

    def format(self, sources: dict[int, str] | None = None) -> str:
        head = f"{self.exc_type}: {self.message}" if self.message else self.exc_type
        return render_traceback(self.frames, head, sources)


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
    args: tuple = ()
    frames: list[Frame] = field(default_factory=list)
    source: dict[int, str] | None = None

    def __str__(self) -> str:
        return f"{self.exc_type}: {self.message}" if self.message else self.exc_type
