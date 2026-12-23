"""Turning an outcome into the text the model and the UI see."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from ctx.agent.tools.base import BaseTool
from ctx.code.tools.grammars import constrained
from ctx.protocol.types import ToolResult

from .ast import _ast_ladder
from .backends import _refusal, _rel, _scan
from .files import _files_ladder
from .ladder import _content_ladder
from .params import SearchParams
from .results import Outcome
from .shared import TIMEOUT_SECONDS

# =================================================================================================
# Rendering
# =================================================================================================


def _ms(elapsed: float) -> str:
    return f"{round(elapsed * 1000)}ms" if elapsed < 1 else f"{elapsed:.1f}s"


def _files_word(count: int) -> str:
    return f"{count} file" if count == 1 else f"{count} files"


def _pattern_label(params: SearchParams) -> str:
    # `a|b` is the union in content mode; in files/ast mode these are names or
    # separate patterns, so a comma-word list reads as one.
    label = (", " if params.mode in ("files", "ast") else "|").join(params.pattern_list())
    return label if len(label) <= 80 else label[:77] + "..."


def _result(params: SearchParams, outcome: Outcome, elapsed: float) -> ToolResult:
    pattern = _pattern_label(params)
    scope = _rel(params.scope(), Path.cwd()) or "."
    base: dict[str, Any] = {
        "mode": params.mode,
        "pattern": pattern,
        "glob": params.glob,
        "scope": scope,
        "backend": outcome.backend,
        "scanned": outcome.scanned,
        "truncated": outcome.truncated,
        "byte_capped": outcome.byte_capped,
        "counts": [[key, value] for key, value in outcome.counts.items()],
        "elapsed": round(elapsed, 3),
    }
    rows = [{"path": hit.path, "line": hit.line, "text": hit.text} for hit in outcome.hits[:40]]
    total = outcome.total or (len(outcome.files) if params.mode == "files" else len(outcome.hits))
    shown = len(rows) if params.mode != "files" else min(len(outcome.files), 40)
    ui_data = {**base, "rows": rows, "files": outcome.files[:40], "total": total, "shown": shown}

    if outcome.error:
        return ToolResult(
            success=False,
            result=f"Search failed: {outcome.error}",
            ui_summary=f"Couldn't search {pattern}",
            ui_data={**ui_data, "error": outcome.error},
        )
    if outcome.timed_out:
        partial = f", {len(outcome.hits)} found first" if outcome.hits else ""
        return ToolResult(
            success=False,
            result=(
                f"Search timed out after {TIMEOUT_SECONDS:.0f}s{partial} · "
                f"narrow the path or add a glob"
            ),
            ui_summary=f"Timed out after {TIMEOUT_SECONDS:.0f}s",
            ui_data={**ui_data, "error": "timed out"},
        )

    if params.mode == "files":
        shown = len(outcome.files)
        total = outcome.total or shown
        summary = (
            f"{shown} of {_files_word(total)} · {_ms(elapsed)}"
            if total > shown
            else f"{_files_word(total)} · {_ms(elapsed)}"
        )
        if not total:
            hint = " Give a path, a glob, or a wider pattern."
            ui_summary = f"No files in {outcome.scanned} scanned"
            return ToolResult(
                success=True,
                result=(
                    f"No files matching {pattern!r} in {_files_word(outcome.scanned)} · "
                    f"{outcome.backend}.{hint}"
                ),
                ui_summary=ui_summary,
                ui_data=ui_data,
            )
        body = "\n".join(outcome.files)
        if outcome.truncated:
            body += f"\n… showing {shown} of {total}; narrow the pattern or add a glob."
        if outcome.byte_capped:
            body += "\n… output passed the byte cap; narrow the scope or add a glob."
        return ToolResult(
            success=True,
            result=(f"{_files_word(shown)} matching {pattern!r} · {outcome.backend}\n{body}"),
            ui_summary=summary,
            ui_data=ui_data,
        )

    total = len(outcome.hits)
    found = outcome.total or total
    at_least = "+" if outcome.total_at_least else ""
    file_count = len(dict.fromkeys(hit.path for hit in outcome.hits))
    if not total:
        # A file scope scans no files, so it is named instead of counted, and
        # ignore rules have nothing to do with it.
        single = params.scope().is_file()
        where = params.scope().name if single else _files_word(outcome.scanned)
        hint = ""
        if not single:
            # No "pass no_ignore=true": that field is deliberately not in the
            # schema (see SearchParams), so a hint naming it is a dead end.
            hint = " Ignored files were skipped."
        return ToolResult(
            success=True,
            result=f"No matches for {pattern!r} in {where} · {outcome.backend}.{hint}",
            ui_summary=f"No matches in {where}",
            ui_data=ui_data,
        )
    lines = [f"{hit.path}:{hit.line}:{hit.text}" for hit in outcome.hits]
    if outcome.counts:
        counts = " · ".join(f"{key} {value}" for key, value in outcome.counts.items())
        lines.insert(0, counts)
    if outcome.truncated:
        lines.append(
            f"… showing {total} of {found}{at_least} matches; narrow the pattern or add a glob."
        )
    if outcome.byte_capped:
        lines.append("… output passed the byte cap; narrow the pattern or add a glob.")
    lines.insert(
        0,
        (
            f"{total} match{'es' if total != 1 else ''} in "
            f"{_files_word(file_count)} · {outcome.backend}"
        ),
    )
    plural = "es" if total != 1 else ""
    summary = f"{total} match{plural} in {_files_word(file_count)} · {_ms(elapsed)}"
    return ToolResult(success=True, result="\n".join(lines), ui_summary=summary, ui_data=ui_data)


def _failed(params: SearchParams, message: str) -> ToolResult:
    return ToolResult(
        success=False,
        result=f"Search failed: {message}",
        ui_summary=message,
        ui_data={"mode": params.mode, "pattern": _pattern_label(params), "error": message},
    )


class SearchTool(BaseTool[SearchParams]):
    name = "search"
    constrained_sampling = constrained("search")
    params = SearchParams
    description = (
        "Search files three ways: mode='content' (default) for a regex over text, "
        "mode='files' for a filename glob, mode='ast' for a code pattern where `$X` is "
        "one node and `$$$X` any run of them, which finds call sites a regex misses. "
        "A list runs several patterns in one pass. Replaces grep/rg/find in bash."
    )
    mutating = False
    parallel_safe = True

    def format_call(self, params: SearchParams) -> str:
        pattern = _pattern_label(params)
        if params.mode == "files":
            return f"files {pattern}"
        return pattern

    async def execute(
        self, params: SearchParams, cancel_event: asyncio.Event | None = None
    ) -> ToolResult:
        started = time.monotonic()
        if cancel_event is not None and cancel_event.is_set():
            return ToolResult(success=False, result="Search cancelled.", ui_summary="Cancelled")
        if not params.query().strip():
            return _failed(params, "give a pattern")
        scope = params.scope()
        refusal = _refusal(scope, params)
        if refusal:
            return _failed(params, refusal)
        if not scope.exists():
            return _failed(params, f"no such path: {params.path or scope}")
        cwd = Path.cwd()

        if params.mode == "ast":
            outcome = await _ast_ladder(params, scope, cwd)
        elif scope.is_file():
            outcome = (
                _scan(params, [scope], cwd, "python")
                if params.mode == "content"
                else Outcome(files=[_rel(scope, cwd)], backend="path")
            )
        elif params.mode == "files":
            outcome = await _files_ladder(params, scope, cwd)
        else:
            outcome = await _content_ladder(params, scope, cwd)
        return _result(params, outcome, time.monotonic() - started)
