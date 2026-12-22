"""``pydantic.ValidationError`` and the misuse errors pydantic raises.

A failed validation collects :class:`~sandbox.rt.stdlib.pydantic_rt.catalogue.LineError` records;
the exception snapshots each input and renders ``str(exc)`` once, so ``errors()``,
``error_count()``, ``json()`` and ``title`` read plain data, as the reference does.
"""

from __future__ import annotations

from typing import Any

from sandbox.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from sandbox.rt.stdlib.pydantic_rt.catalogue import ERROR_URL_PREFIX, LineError

#: The documentation link a ``PydanticUserError`` with a ``code`` ends with.
USER_ERROR_URL_PREFIX = "https://errors.pydantic.dev/2.14/u/"

#: The fixed ``code`` of ``PydanticSchemaGenerationError``.
SCHEMA_GENERATION_CODE = "schema-for-unknown-type"


def _input_type(value: Any) -> str:
    """pydantic's ``input_type`` name for a Python value."""
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, bytes):
        return "bytes"
    if isinstance(value, list):
        return "list"
    if isinstance(value, tuple):
        return "tuple"
    if isinstance(value, dict):
        return "dict"
    if isinstance(value, set):
        return "set"
    if isinstance(value, frozenset):
        return "frozenset"
    return "python"


class _ValidationError(Exception):
    """``pydantic.ValidationError``: the line errors one failed validation collected."""

    def __init__(self, title: str, lines: list[LineError], hide_input: bool = False) -> None:
        self.title = title
        self.lines = lines
        self.hide_input = hide_input
        super().__init__(self._display())

    def errors(self, *, include_url: bool = True, include_context: bool = True) -> list[Any]:
        return [
            line.as_dict(include_url=include_url)
            if include_context or line.ctx is None
            else _without_ctx(line, include_url)
            for line in self.lines
        ]

    def error_count(self) -> int:
        return len(self.lines)

    def json(self, *, indent: int | None = None) -> str:
        import json as _json

        return _json.dumps(self.errors(), indent=indent)

    def _display(self) -> str:
        count = len(self.lines)
        plural = "" if count == 1 else "s"
        parts = [f"{count} validation error{plural} for {self.title}"]
        for index, line in enumerate(self.lines):
            if index > 0:
                parts.append("")
            parts.append(self._pretty(line))
        return "\n".join(parts)

    def _pretty(self, line: LineError) -> str:
        out: list[str] = []
        if line.loc:
            steps = []
            for step in reversed(line.loc):
                item = step[1] if isinstance(step, tuple) and step[0] == "union" else step
                steps.append(f"`{item}`" if isinstance(item, str) and "." in item else str(item))
            out.append(".".join(steps))
        text = f"  {line.message} [type={line.error_type}"
        if not self.hide_input:
            text += f", input_value={line.input!r}, input_type={_input_type(line.input)}"
        text += "]"
        out.append(text)
        out.append(f"    For further information visit {ERROR_URL_PREFIX}{line.error_type}")
        return "\n".join(out)


def _without_ctx(line: LineError, include_url: bool) -> dict[str, Any]:
    entry = line.as_dict(include_url=include_url)
    entry.pop("ctx", None)
    return entry


class _PydanticUserError(Exception):
    """``pydantic.PydanticUserError``: the caller used the API wrongly."""

    def __init__(self, message: str, code: str | None = None) -> None:
        self.message = message
        self.code = code
        text = (
            f"{message}\n\nFor further information visit {USER_ERROR_URL_PREFIX}{code}"
            if code is not None
            else message
        )
        super().__init__(text)


class _PydanticSchemaGenerationError(Exception):
    """``pydantic.PydanticSchemaGenerationError``: no validator for the hint."""


def raise_lines(title: str, lines: list[LineError]) -> MontyExit:
    """The sandbox exception a failed validation propagates."""
    return MontyExit(_ValidationError(title, lines))


def user_error(message: str, code: str | None = None) -> MontyExit:
    return MontyExit(_PydanticUserError(message, code))


def schema_error(message: str) -> MontyExit:
    return MontyExit(_PydanticSchemaGenerationError(message))


#: Names the exception registry so tracebacks and ``except`` clauses report pydantic's classes.
def register(interp: Any) -> None:
    del interp
    from sandbox.rt.exceptions import register_exception_class

    register_exception_class("ValidationError", _ValidationError)
    register_exception_class("PydanticUserError", _PydanticUserError)
    register_exception_class("PydanticSchemaGenerationError", _PydanticSchemaGenerationError)
    # ``ValidationError`` is a ``ValueError`` in pydantic, so ``except ValueError`` catches it.
    EXCEPTION_CLASSES.setdefault("ValidationError", _ValidationError)
