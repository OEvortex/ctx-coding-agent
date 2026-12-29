"""Index tool for vx — a file's shape instead of its bytes."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, model_validator

from ctx.agent.tools.base import BaseTool, ToolResult
from ctx.code.tools._tool_utils import shorten_path
from ctx.code.tools.grammars import constrained

from .retrieve import at_view, budget_view, focus_view
from .scan import iter_files
from .skeleton import estimate_tokens, index_source

#: Files one directory call may walk before the budget runs out.
MAX_FILES = 200
#: Result text the model reads back.
MAX_RESULT_CHARS = 30_000
#: Directory overviews default to a cap; a single file's skeleton is small enough on its own.
DIRECTORY_BUDGET = 2_000


class IndexParams(BaseModel):
    path: str = Field(
        description=(
            "File or directory path — absolute, ~/, $VAR, or relative to the working directory"
        )
    )
    focus: str | None = Field(
        default=None,
        description=(
            "Only items whose name or signature matches this regex (case-insensitive); their "
            "parents come along for context"
        ),
    )
    at: int | None = Field(
        default=None, description="1-based line: print the body of the item containing it"
    )
    budget: int | None = Field(
        default=None,
        ge=200,
        le=20_000,
        description=(
            "Token cap: items come in value order and the last line reports what was left out "
            f"(default {DIRECTORY_BUDGET} for a directory)"
        ),
    )
    depth: int | None = Field(
        default=None, ge=1, le=20, description="Nesting depth to print (default all)"
    )

    @model_validator(mode="before")
    @classmethod
    def _accept_aliases(cls, value: Any) -> Any:
        """Take the names other outline/index tools use for the same fields."""
        if not isinstance(value, dict):
            return value
        data = dict(value)
        for key in ("file_path", "filepath", "filename", "file", "dir", "directory"):
            candidate = data.get(key)
            if not data.get("path") and isinstance(candidate, str) and candidate.strip():
                data["path"] = candidate.strip()
        for key in ("query", "pattern", "name", "symbol", "match"):
            candidate = data.get(key)
            if data.get("focus") is None and isinstance(candidate, str) and candidate.strip():
                data["focus"] = candidate.strip()
        for key in ("line", "line_number"):
            candidate = data.get(key)
            if data.get("at") is None and isinstance(candidate, int):
                data["at"] = candidate
        for key in ("max_tokens", "tokens", "limit"):
            candidate = data.get(key)
            if data.get("budget") is None and isinstance(candidate, int) and candidate > 0:
                data["budget"] = candidate
        return data


class IndexTool(BaseTool[IndexParams]):
    name = "index"
    constrained_sampling = constrained("index")
    tool_icon = "≡"
    params = IndexParams
    mutating = False
    parallel_safe = True
    description = (
        "Show what a file or directory defines without reading it: types, functions and "
        "constants with the line span of each body and a compressed signature (`c 158-3784 "
        "VxApp`, `fa 369-417 run`, `f 515-603 _init_runtime (self)`). A skeleton is about 7% "
        "of the file's tokens: first look at unfamiliar code, then `read` the lines you picked. "
        "`focus` returns only definitions matching a regex (cheapest 'where is X'); `at` "
        "returns the body of the item at a line; `budget` caps the answer and says what was "
        "left out. Python via ast, other languages via built-in mini-ts outline parser. "
        "For code patterns use "
        "`search` mode='ast'."
    )

    def format_call(self, params: IndexParams) -> str:
        text = shorten_path(params.path)
        if params.focus:
            return f"{text} ~ {params.focus}"
        if params.at is not None:
            return f"{text}:{params.at}"
        if params.budget:
            return f"{text} ({params.budget} tok)"
        return text

    async def execute(
        self, params: IndexParams, cancel_event: asyncio.Event | None = None
    ) -> ToolResult:
        target = Path(os.path.expandvars(os.path.expanduser(params.path)))
        if not target.exists():
            return ToolResult(
                success=False,
                result=f"{params.path} does not exist",
                ui_summary=f"[red]no such path[/red] {shorten_path(params.path)}",
            )
        if cancel_event is not None and cancel_event.is_set():
            return ToolResult(success=False, result="cancelled")

        if target.is_dir():
            if params.at is not None:
                return ToolResult(
                    success=False,
                    result="`at` needs a single file; pass a path to one file",
                    ui_summary="[red]at needs a file[/red]",
                )
            return await asyncio.to_thread(self._directory, target, params)
        return await asyncio.to_thread(self._file, target, params)

    # -- one file ----------------------------------------------------------------

    def _file(self, target: Path, params: IndexParams) -> ToolResult:
        text = target.read_text(encoding="utf-8", errors="replace")
        skeleton = index_source(text, _display_path(target))
        if skeleton.language == "unknown":
            return ToolResult(
                success=False,
                result=f"no grammar for {target.suffix or 'this file'} — read it directly",
                ui_summary="[yellow]not a code file[/yellow]",
            )
        if params.at is not None:
            view = at_view(text, skeleton, params.at, pattern=params.focus)
            if view is None:
                if params.at > skeleton.total_lines:
                    return ToolResult(
                        success=False,
                        result=f"{_display_path(target)} has {skeleton.total_lines} lines; "
                        f"line {params.at} is past the end",
                        ui_summary="[red]line past end of file[/red]",
                    )
                return ToolResult(
                    success=False,
                    result=f"no definition contains line {params.at} in "
                    f"{_display_path(target)} (module-level code between definitions is not an "
                    "item); read that range instead",
                    ui_summary="[red]no item at that line[/red]",
                )
            return self._ok(view, skeleton, params)
        if params.focus is not None:
            return self._ok(
                focus_view(skeleton, params.focus, params.depth or 99), skeleton, params
            )
        if params.budget is not None:
            return self._ok(
                budget_view(skeleton, params.budget, params.depth or 99), skeleton, params
            )
        return self._ok(skeleton.render(max_depth=params.depth or 99), skeleton, params)

    # -- a directory -------------------------------------------------------------

    def _directory(self, target: Path, params: IndexParams) -> ToolResult:
        files = iter_files([str(target)])[:MAX_FILES]
        if not files:
            return ToolResult(
                success=False,
                result=f"{_display_path(target)} holds no files in a language index can read",
                ui_summary="[red]nothing to index[/red]",
            )
        parts: list[str] = []
        header_estimate = 24  # `N of M files · K items`
        total = max(1, (params.budget or DIRECTORY_BUDGET) - header_estimate)
        used = 0
        items = 0
        shown = 0
        for path in files:
            remaining = max(1, total - used)
            share = max(60, remaining // max(1, len(files) - shown))
            text = path.read_text(encoding="utf-8", errors="replace")
            skeleton = index_source(text, _display_path(path))
            if params.focus is not None:
                view = focus_view(skeleton, params.focus, params.depth or 99)
                if "no items match" in view:
                    continue
            else:
                view = budget_view(skeleton, min(share, remaining), params.depth or 99)
            parts.append(view)
            used += estimate_tokens(view)
            items += skeleton.count()
            shown += 1
            if used >= total:
                break
        if not parts:
            return ToolResult(
                success=False,
                result=f"no definition in {_display_path(target)} matches {params.focus!r}",
                ui_summary=f"[yellow]no match for[/yellow] {params.focus}",
            )
        header = f"{shown} of {len(files)} files · {items} items"
        left = len(files) - shown
        body = "\n\n".join(parts)
        if left > 0:
            body += f"\n\n… {left} more files not shown (narrow with focus or a path)"
        result = _clip(f"{header}\n{body}")
        return ToolResult(
            success=True,
            result=result,
            ui_summary=f"{shown} files · {items} items · {estimate_tokens(result)} tok",
        )

    # -- shared ------------------------------------------------------------------

    def _ok(self, view: str, skeleton, params: IndexParams) -> ToolResult:
        result = _clip(view)
        tokens = estimate_tokens(result)
        if params.focus is not None:
            count = max(0, len(result.splitlines()) - 2)
            noun = "item" if count == 1 else "items"
            summary = f"focus {params.focus!r}: {count} {noun} · {tokens} tok"
        elif params.at is not None:
            summary = f"lines {params.at}± · {tokens} tok"
        else:
            saved = 100 - round(100 * tokens / max(skeleton.full_tokens, 1))
            shape = f"{skeleton.total_lines} lines · {skeleton.count()} items · {tokens} tok"
            summary = shape if saved <= 0 else f"{shape} ({saved}% of a read)"
        return ToolResult(success=True, result=result, ui_summary=summary)


def _display_path(path: Path) -> str:
    """The path as the agent typed it: relative to the cwd when it is below it."""
    try:
        return str(path.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(path)


def _clip(text: str) -> str:
    if len(text) <= MAX_RESULT_CHARS:
        return text
    return text[:MAX_RESULT_CHARS] + "\n… output truncated — narrow with focus, budget or a path"
