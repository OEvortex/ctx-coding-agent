"""Text primitives shared by every reducer: no command knowledge lives here."""

# ruff: noqa: RUF002 — `×` is the glyph reduced output prints
from __future__ import annotations

import re

from ctx.term.escapes import Escape

ANSI_RE = re.compile(rf"{Escape.ESC}\[[0-9;]*[a-zA-Z]")
SPINNER_RE = re.compile(r"^[\s\-\\|/⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏◐◓◑◒|]+$")
PROGRESS_RE = re.compile(r"^\s*(\d{1,3})\s?%|\[[#=>. ]{4,}\]|^\s*\d+% \|")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def truncate(line: str, limit: int, marker: str = "…") -> str:
    if limit <= 0 or len(line) <= limit:
        return line
    if limit <= len(marker):
        return marker
    return line[: limit - len(marker)].rstrip() + marker


def estimate_tokens(text: str) -> int:
    return max(0, len(text) // 4)


def human_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} GB"


def collapse_repeats(lines: list[str]) -> list[str]:
    """Fold runs of identical lines into `line ×N`, which is most of a log's bulk."""
    out: list[str] = []
    previous: str | None = None
    count = 0
    for line in lines:
        if line == previous:
            count += 1
            continue
        if count > 1:
            out.append(f"{previous} ×{count}")
        previous, count = line, 1
        out.append(line)
    if count > 1 and previous is not None:
        out.append(f"{previous} ×{count}")
    return out


def drop_noise(lines: list[str], spinner: bool = True) -> list[str]:
    """Remove carriage-return progress, spinner frames and progress bars."""
    out = []
    for line in lines:
        cleaned = line.split("\r")[-1]
        if not cleaned.strip():
            continue
        if spinner and SPINNER_RE.match(cleaned):
            continue
        if PROGRESS_RE.search(cleaned):
            continue
        out.append(cleaned)
    return out


def head_tail(lines: list[str], head: int, tail: int, note: str = "line") -> list[str]:
    """Keep the start and the end, because the summary and the errors live at the end."""
    if len(lines) <= head + tail:
        return lines
    hidden = len(lines) - head - tail
    return [*lines[:head], f"… {hidden} more {note}{'' if hidden == 1 else 's'} …", *lines[-tail:]]


def squeeze(lines: list[str]) -> list[str]:
    """Collapse blank runs to one and trailing whitespace away; apply to any output."""
    out: list[str] = []
    for line in lines:
        stripped = line.rstrip()
        if not stripped and (not out or not out[-1]):
            continue
        out.append(stripped)
    while out and not out[-1]:
        out.pop()
    return out
