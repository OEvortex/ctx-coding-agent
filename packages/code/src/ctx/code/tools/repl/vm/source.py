"""The optional first-line options header of a program, in pi's ``// @options:`` style.

A program may start with::

    # @options: {"timeout_s": 30, "max_output_chars": 8000}

The header is removed before compiling, with an empty line kept in its place so tracebacks
keep the same line numbers the model wrote. Unknown fields and malformed JSON fail the run
before anything executes.
"""

from __future__ import annotations

import json
from typing import Any

OPTIONS_PREFIX = "# @options:"


class SourceError(ValueError):
    """The program's options header is malformed or names an unknown field."""


_ALIASES = {
    "timeout_s": "timeout_s",
    "timeout_ms": "timeout_ms",
    "max_output_chars": "max_output_chars",
    "max_output_tokens": "max_output_tokens",
    "max_tool_calls": "max_tool_calls",
    "memory_limit_mb": "memory_limit_mb",
}


def parse_source(source: str) -> tuple[dict[str, Any], str]:
    """Return ``(options, code)`` with the header line replaced by an empty line."""
    text = source or ""
    lines = text.splitlines(keepends=True)
    if not lines:
        return {}, text
    first = lines[0].rstrip("\r\n")
    stripped = first.lstrip()
    if not stripped.startswith(OPTIONS_PREFIX):
        return {}, text
    payload = stripped[len(OPTIONS_PREFIX) :].strip()
    if not payload:
        raise SourceError("options header is empty; expected a JSON object after '# @options:'")
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise SourceError(f"options header is not valid JSON: {exc.msg}") from None
    if not isinstance(data, dict):
        raise SourceError("options header must be a JSON object")
    options: dict[str, Any] = {}
    for key, value in data.items():
        if key not in _ALIASES:
            raise SourceError(f"unknown option {key!r} in options header")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SourceError(f"option {key!r} must be a number")
        if value <= 0:
            raise SourceError(f"option {key!r} must be positive")
        options[_ALIASES[key]] = value
    remainder = "\n" + "".join(lines[1:]) if len(lines) > 1 else "\n"
    return options, remainder


def resolve_options(
    options: dict[str, Any],
    *,
    timeout_s: float | None = None,
    max_output_chars: int | None = None,
    max_tool_calls: int | None = None,
    memory_limit_mb: int | None = None,
) -> dict[str, Any]:
    """Merge explicit tool arguments over header options, normalising aliases."""
    resolved: dict[str, Any] = {}
    if timeout_s is not None:
        resolved["timeout_s"] = float(timeout_s)
    elif "timeout_s" in options:
        resolved["timeout_s"] = float(options["timeout_s"])
    elif "timeout_ms" in options:
        resolved["timeout_s"] = float(options["timeout_ms"]) / 1000.0
    if max_output_chars is not None:
        resolved["max_output_chars"] = int(max_output_chars)
    elif "max_output_chars" in options:
        resolved["max_output_chars"] = int(options["max_output_chars"])
    elif "max_output_tokens" in options:
        resolved["max_output_chars"] = int(options["max_output_tokens"]) * 4
    if max_tool_calls is not None:
        resolved["max_tool_calls"] = int(max_tool_calls)
    elif "max_tool_calls" in options:
        resolved["max_tool_calls"] = int(options["max_tool_calls"])
    if memory_limit_mb is not None:
        resolved["memory_limit_mb"] = int(memory_limit_mb)
    elif "memory_limit_mb" in options:
        resolved["memory_limit_mb"] = int(options["memory_limit_mb"])
    return resolved


__all__ = ["OPTIONS_PREFIX", "SourceError", "parse_source", "resolve_options"]
