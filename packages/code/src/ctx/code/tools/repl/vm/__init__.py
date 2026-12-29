"""The CPython VM behind ``run_python``: a persistent kernel, its client, and the session.

A program runs as real Python in a long-lived kernel process with the user's own
filesystem, network and subprocess access — the VM boundary is the process, not a
capability allowlist. Host tools stay async callables bound into the namespace, so a
program's tool calls round-trip to the host through the same validation and permission gate
as a direct call.
"""

from ctx.code.tools.repl.tools import (
    ScanError,
    ToolHooks,
    ToolInvocation,
    ToolOutcome,
    ToolSpec,
    scan_tools,
)
from ctx.code.tools.repl.vm.session import Cell, Limits, RunResult, Session
from ctx.code.tools.repl.vm.source import SourceError, parse_source, resolve_options

__all__ = [
    "Cell",
    "Limits",
    "RunResult",
    "ScanError",
    "Session",
    "SourceError",
    "ToolHooks",
    "ToolInvocation",
    "ToolOutcome",
    "ToolSpec",
    "parse_source",
    "resolve_options",
    "scan_tools",
]
