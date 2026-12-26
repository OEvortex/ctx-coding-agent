"""The tool contract the VM exposes: specs, hooks, and static ``tools.<path>`` scanning.

Every host capability a program can reach is a :class:`ToolSpec` with a model-visible
description and signature. Hooks surround every admitted call, keyed by
``<runId>:<callId>``, so the host can authorize, trace or refuse calls without the program
seeing the gate. ``scan_tools`` mirrors Code Mode's ``scanTools``: a bare ``tools`` value
(alias, dynamic subscript, or passing it to a call) fails before anything runs.
"""

from __future__ import annotations

import ast
import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

_CALLABLE = Callable[..., Any]


class ScanError(Exception):
    """The program references ``tools`` in a form that hides which tool it calls."""

    def __init__(self, message: str, line: int = 0, *, syntax: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.syntax = syntax

    def format(self, source: str) -> str:
        text = (
            f"UnsupportedSyntax: {self.message} (line {self.line})"
            if self.line
            else (f"UnsupportedSyntax: {self.message}")
        )
        lines = source.splitlines()
        if 0 < self.line <= len(lines):
            text += f"\n{self.line:>3} | {lines[self.line - 1]}"
        return text


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """One host capability, with the contract the model sees."""

    name: str
    fn: _CALLABLE
    description: str = ""
    signature: str = ""
    async_: bool | None = None
    idempotent: bool = False
    durable: bool = False

    @property
    def path(self) -> str:
        return self.name

    @property
    def __name__(self) -> str:
        return getattr(self.fn, "__name__", self.name)


@dataclass(frozen=True, slots=True)
class ToolInvocation:
    """One admitted or refused host call, passed to before/after hooks."""

    path: str
    key: str
    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    spec: ToolSpec | None = None


@dataclass(slots=True)
class ToolOutcome:
    """How a host call ended."""

    status: str  # "success" | "failure" | "interrupted" | "denied"
    value: Any = None
    error: str = ""


@dataclass(slots=True)
class ToolHooks:
    """Host callbacks around every tool call; a failing ``before`` denies it."""

    before: Callable[[ToolInvocation], Any] | None = None
    after: Callable[[ToolInvocation, ToolOutcome], Any] | None = None


@dataclass(slots=True)
class ToolCallRecord:
    """One call retained for the run's transcript."""

    path: str
    key: str
    status: str
    error: str = ""
    result_len: int = 0
    duration_ms: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


def is_async(fn: _CALLABLE) -> bool:
    if inspect.iscoroutinefunction(fn):
        return True
    try:
        return inspect.iscoroutinefunction(fn.__call__)
    except AttributeError:
        return False


def scan_tools(code: str) -> list[str]:
    """Every static ``tools.<path>`` reference in ``code``, in first-seen order."""
    try:
        tree = ast.parse(code, "<tools>", "exec")
    except SyntaxError as exc:
        raise ScanError(exc.msg or "invalid syntax", exc.lineno or 0, syntax=True) from None
    found: list[str] = []
    seen: set[str] = set()
    parents: dict[int, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[id(child)] = parent

    def fail(node: ast.AST, message: str) -> ScanError:
        return ScanError(message, getattr(node, "lineno", 0))

    for node in ast.walk(tree):
        if not isinstance(node, ast.Name) or node.id != "tools":
            continue
        if not isinstance(node.ctx, ast.Load):
            raise fail(node, "tools cannot be reassigned in a program")
        chain: list[str] = []
        current: ast.AST = node
        while True:
            parent = parents.get(id(current))
            if isinstance(parent, ast.Attribute):
                chain.append(parent.attr)
                current = parent
            elif isinstance(parent, ast.Subscript) and parent.value is current:
                raise fail(
                    parent, "tools must be called by static name (tools.<path>), not by subscript"
                )
            else:
                break
        if not chain:
            raise fail(node, "tools must be called directly as tools.<path>(...)")
        path = ".".join(chain)
        if path not in seen:
            seen.add(path)
            found.append(path)
    return found


__all__ = [
    "ScanError",
    "ToolCallRecord",
    "ToolHooks",
    "ToolInvocation",
    "ToolOutcome",
    "ToolSpec",
    "is_async",
    "scan_tools",
]
