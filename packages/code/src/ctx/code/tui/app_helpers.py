"""The free-function helpers of the vx TUI: stream folding, tool-block fill, git branch.

Kept out of :mod:`ctx.code.app` so the app module is the class and its wiring,
and these pure helpers can be imported and tested on their own.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from contextlib import suppress
from typing import Any

from ctx.code.tui import blocks, sidebar
from ctx.code.tui.blocks.base import _short
from ctx.term import ansi

_TERMINAL_LINGER_SECONDS = 6.0


def _release_boot_memory() -> None:
    """Hand boot's freed arenas back to the OS.

    Loading the runtime allocates (and drops) far more than it keeps; the
    glibc arenas holding the corpses stay in RSS -- measured ~18 MiB of the
    idle footprint. One collect+trim after boot returns them. ``malloc_trim``
    is glibc-only, hence the guarded ctypes load; elsewhere the collect
    alone still runs.
    """
    with suppress(Exception):
        import gc

        gc.collect()
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)


def _silence_terminal_logging() -> None:
    """Keep log records off the terminal the painter owns.

    With no logging configured anywhere, Python's last-resort handler sends
    WARNING+ records (the SDKs' retry notices) to stderr, which lands on the
    alternate screen at the cursor -- the composer row -- and the row-diff
    painter never repaints that row, so the stray text sits in the input
    box until the row next changes. A NullHandler on the root logger
    retires the last-resort handler; failures still reach the user as
    transcript notices.
    """
    root_logger = logging.getLogger()
    if not any(isinstance(h, logging.NullHandler) for h in root_logger.handlers):
        root_logger.addHandler(logging.NullHandler())


def _coalesce_deltas(events: list[Any]) -> list[Any]:
    """Fold consecutive delta events into one event each, in place.

    A slow frame lets tokens back up in the queue; applying a backlog one
    token at a time re-copies the growing reply per token (``text += delta``)
    and re-parses a streaming patch's arguments per token -- a second stall
    stacked on the render that caused the backlog. One folded append per
    drain lands the same transcript. Tool-args deltas carrying a snapshot
    keep only the latest snapshot, which is all the handler reads.
    """
    merged: list[Any] = []
    for ev in events:
        if merged:
            prev = merged[-1]
            name = type(ev).__name__
            if name == type(prev).__name__ and name in ("TextDeltaEvent", "ThinkingDeltaEvent"):
                prev.delta += ev.delta
                continue
            if (
                name == "ToolArgsDeltaEvent"
                and type(prev).__name__ == "ToolArgsDeltaEvent"
                and prev.tool_call_id == ev.tool_call_id
            ):
                snapshot = (
                    getattr(ev, "partial_arguments", None)
                    or getattr(ev, "snapshot", None)
                    or getattr(ev, "arguments", None)
                )
                if snapshot:
                    merged[-1] = ev
                else:
                    prev.delta += ev.delta
                continue
        merged.append(ev)
    return merged


def _fit_size(size: tuple[int, int]) -> tuple[int, int]:
    """Clamp a ``(rows, cols)`` report to something a frame can be laid out in.

    ``TIOCGWINSZ`` can report 0 mid-resize (or on a terminal that never got a
    size), and a zero here once meant ``"".join`` over ``range(cols)`` and a
    dead session. One cell is the smallest frame worth painting.
    """
    rows, cols = size
    return max(1, rows), max(1, cols)


def _job_rows() -> list[sidebar.JobRow]:
    """The tasks to draw: the running ones, plus any that just finished.

    A finished task lingers for a few seconds so its final state is readable,
    then drops; with no running and no lingering jobs left the Terminals section
    hides on its own. The registry keeps finished jobs for ``bash`` status.
    """
    from ctx.code.jobs import REGISTRY

    now = time.monotonic()
    rows: list[sidebar.JobRow] = []
    for job in REGISTRY.all():
        running = job.status == "running"
        recent = job.ended is not None and (now - job.ended) <= _TERMINAL_LINGER_SECONDS
        if running or recent:
            rows.append(
                sidebar.JobRow(
                    id=job.id, command=job.command, status=job.status, label=job.label()
                )
            )
    return rows


#: A row widened to ``width`` visible cells, escapes kept intact. ``app``
#: imports the name, so it stays an alias rather than a second copy.
_pad_to = ansi.pad


def _make_tool_status_block(tool_name: str) -> blocks.ToolStatusBlock:
    """Create a specialized status block for the given tool name."""
    if tool_name == "read":
        return blocks.ReadToolStatus(status="running")
    if tool_name == "bash":
        return blocks.BashToolStatus(status="running")
    if tool_name == "apply_patch":
        return blocks.ApplyPatchToolStatus(status="running")
    if tool_name == "grep":
        return blocks.GrepToolStatus(status="running")
    if tool_name == "search":
        return blocks.SearchToolStatus(status="running")
    if tool_name in ("web", "web_search", "web_fetch"):
        return blocks.WebToolStatus(name=tool_name, status="running")
    if tool_name == "run_python":
        return blocks.RunPythonToolStatus(status="running")
    # Fallback to generic block for unknown tools
    return blocks.ToolStatus(name=tool_name, status="running")


def _apply_search(block: blocks.SearchToolStatus, result: Any) -> None:
    """Fill a search row from what the tool reported, not from its arguments."""
    data = getattr(result, "ui_data", None)
    if not isinstance(data, dict):
        _search_error(block, result)
        return
    block.mode = str(data.get("mode") or block.mode)
    block.pattern = str(data.get("pattern") or block.pattern)
    block.backend = str(data.get("backend") or "")
    block.scanned = int(data.get("scanned") or 0)
    block.scope = str(data.get("scope") or block.scope)
    block.glob = str(data.get("glob") or block.glob)
    counts = data.get("counts")
    if isinstance(counts, list):
        block.counts = tuple(
            (str(item[0]), int(item[1]))
            for item in counts
            if isinstance(item, (list, tuple)) and len(item) == 2
        )
    block.total = int(data.get("total") or 0)
    if block.mode == "files":
        block.files = len(data.get("files") or []) or block.total
    else:
        block.matches = len(data.get("rows") or []) or block.total
        rows = data.get("rows")
        if isinstance(rows, list):
            block.files = len({str(row.get("path", "")) for row in rows if isinstance(row, dict)})
    error = data.get("error")
    if isinstance(error, str) and error:
        block.error = error
    _search_error(block, result)


def _search_error(block: blocks.SearchToolStatus, result: Any) -> None:
    """A failed call's reason: the tool's own, or what the harness said.

    A call can fail before the tool sees it -- a cut-off argument stream is a
    JSON error, with no ``ui_data`` at all -- and the row has that message to
    show. Without it the row says "no results", which is a lie about a parse
    error and hides the one thing worth reading.
    """
    if block.error or not getattr(result, "is_error", False):
        return
    for line in _result_lines(result):
        reason = line.strip()
        if reason and reason not in _OUTPUT_MARKERS:
            block.error = _short(reason, 48)
            return


def _search_results(ui_data: Any) -> blocks.SearchResults | None:
    """A search's detail block: the counts line and the hits, when ctrl+o asks.

    Placed after every search, because ctrl+o has to have something to open;
    collapsed, a search is its one-line row alone and this draws nothing.
    """
    if not isinstance(ui_data, dict):
        return None
    counts = tuple(
        (str(item[0]), int(item[1]))
        for item in (ui_data.get("counts") or [])
        if isinstance(item, (list, tuple)) and len(item) == 2
    )
    files = tuple(str(path) for path in (ui_data.get("files") or []))
    rows = ui_data.get("rows") or []
    order: list[str] = []
    grouped: dict[str, list[tuple[int, str]]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        path = str(row.get("path") or "")
        if not path:
            continue
        if path not in grouped:
            grouped[path] = []
            order.append(path)
        grouped[path].append((int(row.get("line") or 0), str(row.get("text") or "")))
    total = int(ui_data.get("total") or 0)
    shown = len(rows) if ui_data.get("mode") != "files" else len(files)
    if not order and not files and len(counts) < 2:
        return None
    return blocks.SearchResults(
        counts=counts,
        groups=tuple((path, tuple(grouped[path])) for path in order),
        files=files,
        more=max(0, total - shown),
    )


def _apply_exit_status(block: blocks.BashToolStatus, result: Any) -> None:
    """Pull a command's exit code and failure reason out of its result.

    ctx reports the code in ``ui_summary`` ("Exit code 2") and the reason is
    what the program wrote, which vx puts after a middle dot on the row.
    """
    if result is None:
        return
    summary = _strip_markup(result.ui_summary or "")
    match = re.search(r"exit code (-?\d+)", summary, re.IGNORECASE)
    if match:
        block.exit_code = int(match.group(1))
    elif not result.is_error:
        # vx says how every command ended, so a command that passed says 0.
        block.exit_code = 0
    if not result.is_error:
        return
    for line in _result_lines(result):
        failure = line.strip()
        if failure and failure not in _OUTPUT_MARKERS:
            block.reason = _short(failure, 60)
            break


#: ctx labels a command's stderr stream; that label is not output.
_OUTPUT_MARKERS = {"[stderr]", "[stdout]"}


def _diff_sections(ui_data: dict[str, Any]) -> list[tuple[str, list[tuple[str, str, str]]]]:
    """A patch's diff, one section per file, from the tool's ``ui_data``."""
    groups = ui_data.get("diff_groups")
    if isinstance(groups, list) and groups:
        sections: list[tuple[str, list[tuple[str, str, str]]]] = []
        for group in groups:
            if not isinstance(group, dict):
                continue
            rows = group.get("lines") or []
            lines = [
                (row[0], row[1], row[2])
                for row in rows
                if isinstance(row, (list, tuple)) and len(row) == 3
            ]
            if lines:
                sections.append((str(group.get("path", "")), lines))
        if sections:
            return sections
    rows = ui_data.get("diff_lines") or []
    lines = [
        (row[0], row[1], row[2])
        for row in rows
        if isinstance(row, (list, tuple)) and len(row) == 3
    ]
    return [("", lines)] if lines else []


def _result_lines(result: Any) -> list[str]:
    """A finished call's output lines, as the model received them."""
    lines: list[str] = []
    for content in getattr(result, "content", None) or []:
        text = getattr(content, "text", None)
        if text:
            lines.extend(str(text).replace("\r", "").rstrip("\n").split("\n"))
    return [line for line in lines if line.strip()]


#: A streaming patch stops at this many rows: the block is a preview of what is
#: arriving, and the finished diff replaces it with real line numbers.
STREAM_MAX_ROWS = 120
#: Files shown while several are being written; the rest land with the result.
STREAM_MAX_OPS = 3


def _stream_patch_sections(
    args: dict[str, Any],
) -> list[tuple[str, list[tuple[str, str, str]], int, int]]:
    """A patch that is still arriving, as ``(path, rows, added, removed)`` per op.

    The arguments are a search/replace patch, not a unified diff, so the rows
    have no line numbers yet: the text is known and the place in the file is
    not. Numbers arrive with the tool's own diff when the patch lands.
    """
    ops = args.get("ops", args.get("edits", []))
    if isinstance(ops, dict):
        ops = [ops]
    if not isinstance(ops, list):
        return []
    sections: list[tuple[str, list[tuple[str, str, str]], int, int]] = []
    for op in ops[:STREAM_MAX_OPS]:
        if not isinstance(op, dict):
            continue
        path = str(op.get("path", op.get("file_path", "")) or "")
        rows: list[tuple[str, str, str]] = []
        new_file = op.get("new_file_content")
        if isinstance(new_file, str) and new_file:
            rows = [("+", "", line) for line in _split_patch_text(new_file)]
        else:
            for key, symbol in (("old_str", "-"), ("new_str", "+")):
                text = op.get(key)
                if isinstance(text, str) and text:
                    rows.extend((symbol, "", line) for line in _split_patch_text(text))
            insert = op.get("insert_line")
            appended = op.get("new_str")
            if insert and isinstance(appended, str) and appended and not rows:
                rows = [("+", "", line) for line in _split_patch_text(appended)]
        if not rows:
            continue
        added = sum(1 for op_sign, _ln, _text in rows if op_sign == "+")
        removed = sum(1 for op_sign, _ln, _text in rows if op_sign == "-")
        sections.append((path, rows[-STREAM_MAX_ROWS:], added, removed))
    return sections


def _split_patch_text(text: str) -> list[str]:
    """The lines written so far; a trailing newline means none is half-written."""
    lines = text.split("\n")
    if text.endswith("\n"):
        lines.pop()
    return lines


def _parse_args(args: Any) -> dict:
    """Parse tool args from string or dict."""
    if isinstance(args, dict):
        return args
    if isinstance(args, str):
        try:
            import json

            return json.loads(args) if args.strip().startswith("{") else {"value": args}
        except Exception:  # noqa: BLE001
            return {"value": args}
    return {}


def _populate_tool_block_args(block: blocks.Block, tool_name: str, args: Any) -> None:
    """Populate specialized block fields from tool arguments."""
    a = _parse_args(args)
    if isinstance(block, blocks.ReadToolStatus):
        path = a.get("path", a.get("file_path", a.get("filename", "")))
        if path:
            block.path = str(path)
        block.start_line = int(a.get("start_line", a.get("line", a.get("offset", 0))))
        block.end_line = int(a.get("end_line", a.get("limit", 0)))
        block.total_lines = int(a.get("total_lines", 0))
        block.is_dir = bool(a.get("is_dir", False))
    elif isinstance(block, blocks.BashToolStatus):
        cmd = a.get("command", a.get("cmd", a.get("value", "")))
        if cmd:
            block.command = str(cmd)
        commentary = a.get("commentary", "")
        if commentary:
            block.commentary = str(commentary)
    elif isinstance(block, blocks.RunPythonToolStatus):
        code = a.get("code", "")
        if code:
            block.code = str(code)
        commentary = a.get("commentary", "")
        if commentary:
            block.commentary = str(commentary)
    elif isinstance(block, blocks.ApplyPatchToolStatus):
        ops = a.get("ops", a.get("edits", []))
        paths = [
            str(op.get("path", "")).strip()
            for op in ops
            if isinstance(op, dict) and str(op.get("path", "")).strip()
        ]
        if paths:
            block.path = paths[0]
            block.files = len(dict.fromkeys(paths))
        else:
            path = a.get("path", a.get("file_path", ""))
            if path:
                block.path = str(path)
    elif isinstance(block, blocks.GrepToolStatus):
        pattern = a.get("pattern", a.get("query", a.get("regex", a.get("search", ""))))
        if pattern:
            block.pattern = str(pattern)
        path = a.get("path", a.get("directory", a.get("root_dir", "")))
        if path:
            block.path = str(path)
    elif isinstance(block, blocks.SearchToolStatus):
        pattern = a.get("pattern", a.get("query", a.get("search", "")))
        patterns = a.get("patterns")
        if not pattern and isinstance(patterns, list) and patterns:
            pattern = "|".join(str(part) for part in patterns if str(part).strip())
        if pattern:
            block.pattern = str(pattern)
        mode = a.get("mode")
        if isinstance(mode, str) and mode:
            block.mode = (
                "files" if mode.lower() in ("files", "file", "paths", "list") else "content"
            )
        scope = a.get("path", a.get("dir", a.get("directory", "")))
        if scope:
            block.scope = str(scope)
        glob = a.get("glob", a.get("include", ""))
        if glob:
            block.glob = str(glob)
    elif isinstance(block, blocks.WebToolStatus):
        mode = a.get("mode")
        if isinstance(mode, str) and mode:
            block.mode = mode.lower()
        query = a.get("query", a.get("search", ""))
        if query:
            block.query = str(query)
        url = a.get("url", a.get("link", ""))
        if url:
            block.url = str(url)
        if block.mode == "fetch" and not block.url and block.query:
            # One field carries both jobs: the payload says which mode reads it.
            block.url, block.query = block.query, ""
    elif isinstance(block, blocks.ToolStatus):
        # Generic fallback. The target is taken again on the finished call,
        # because a streamed argument arrives in pieces: the first parse of
        # {"name": "ctx-tmux-test"} sees "ctx" and would keep it otherwise.
        target = _tool_target(tool_name, args)
        if target:
            block.target = target


def _populate_tool_block_display(block: blocks.Block, display: str) -> None:
    """Fill in display text on specialized blocks if their main field is empty."""
    if isinstance(block, blocks.ReadToolStatus) and not block.path:
        block.path = display
    elif isinstance(block, blocks.BashToolStatus) and not block.command:
        block.command = display
    elif isinstance(block, blocks.ApplyPatchToolStatus) and not block.path:
        # A multi-op call's display is a joined path list, which is not a target.
        if ", " not in display:
            block.path = display
    elif isinstance(block, blocks.GrepToolStatus) and not block.pattern:
        block.pattern = display
    elif isinstance(block, blocks.WebToolStatus) and not block.query and not block.url:
        block.query = display
    elif isinstance(block, blocks.ToolStatus) and not block.target:
        block.target = display


def _strip_markup(text: str) -> str:
    return ansi.strip_ansi(ansi.markup_to_ansi(str(text)))


def _tool_target(name: str, args: Any) -> str:
    """A short vx-style target: ``src/app.py``, ``zig build``, a pattern…"""
    if isinstance(args, str):
        try:
            import json

            args = json.loads(args) if args.strip().startswith("{") else {"value": args}
        except Exception:  # noqa: BLE001
            args = {"value": args}
    if not isinstance(args, dict):
        return ""
    for key in (
        "path",
        "file_path",
        "filename",
        "command",
        "cmd",
        "pattern",
        "query",
        "url",
        "label",
        "name",
        "value",
    ):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return _short(value.strip(), 70)
    return ""


def _name_rank(prefix: str, name: str) -> int | None:
    """0 exact, 1 prefix, 2 substring, 3 subsequence, ``None`` no name match."""
    if not prefix:
        return 0
    if name == prefix:
        return 0
    if name.startswith(prefix):
        return 1
    if prefix in name:
        return 2
    position = 0
    for char in name:
        if position < len(prefix) and char == prefix[position]:
            position += 1
    return 3 if position == len(prefix) else None


def _skill_source(path: str, cwd: str) -> str:
    """vx labels a skill by where it was found (``global .agents``...)."""
    if not path:
        return ""
    absolute = os.path.abspath(path)
    parts = absolute.split(os.sep)
    scope = "workspace" if absolute.startswith(os.path.abspath(cwd)) else "global"
    for marker in (".agents", ".claude", ".codex", ".opencode", ".ctx"):
        if marker in parts:
            return f"{scope} {marker}"
    return f"{scope} skills/"


#: cwd -> (label, monotonic fetch time). The last good label survives a
#: refresh: ``git status`` takes tens of ms, and blanking the hint row for that
#: long every couple of seconds is a visible flicker in the bottom bar.
_BRANCH_STATE: dict[str, tuple[str | None, float]] = {}
_BRANCH_PENDING: set[str] = set()
_BRANCH_TTL = 2.0


def _git_branch(cwd: str) -> str | None:
    """The branch name, with ``*`` when the working tree has uncommitted work."""
    key = os.path.abspath(cwd)
    state = _BRANCH_STATE.get(key)
    now = time.monotonic()
    if state is not None and now - state[1] < _BRANCH_TTL:
        return state[0]
    if key not in _BRANCH_PENDING:
        _BRANCH_PENDING.add(key)
        threading.Thread(target=_fetch_branch, args=(key,), daemon=True).start()
    return state[0] if state is not None else None


def _fetch_branch(cwd: str) -> None:
    try:
        label = _read_git_branch(cwd)
    finally:
        _BRANCH_PENDING.discard(cwd)
    prior = _BRANCH_STATE.get(cwd)
    # A failed read keeps the last good label rather than blinking the hint row;
    # the timestamp still refreshes so the next try comes a TTL later.
    if label is not None or prior is None:
        _BRANCH_STATE[cwd] = (label, time.monotonic())
    else:
        _BRANCH_STATE[cwd] = (prior[0], time.monotonic())
    if len(_BRANCH_STATE) > 64:
        _BRANCH_STATE.clear()


def _read_git_branch(cwd: str) -> str | None:
    try:
        import subprocess

        out = subprocess.run(
            ["git", "status", "--porcelain=v1", "--branch"],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=0.35,
        )
        if out.returncode != 0:
            return None
        lines = out.stdout.splitlines()
        if not lines or not lines[0].startswith("## "):
            return None
        head = lines[0][3:].strip()
        # "main...origin/main [ahead 1]" -> "main"
        branch = head.split("...")[0].split(" ")[0]
        if not branch or branch == "HEAD" or branch.startswith("No commits"):
            return None
        return branch + ("*" if len(lines) > 1 else "")
    except Exception:  # noqa: BLE001
        return None
