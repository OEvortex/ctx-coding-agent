"""Splitting a markdown reply into prose and fenced ```` ```genui ```` programs.

An unclosed fence at the end is a program that is still streaming; its text
stays a growing prefix so a host can feed the delta instead of restarting the
program (and the user's ``$state``) when the closing fence arrives."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Segment:
    """One slice of a reply: prose, or a (possibly still-streaming) program."""

    kind: str  # "text" | "genui"
    text: str
    closed: bool = True


_FENCE_RE = re.compile(r"^```(?P<lang>oui|genui|intelligent-ui|openui)?[ \t]*$", re.IGNORECASE)


def extract_segments(text: str) -> list[Segment]:
    """Split a reply into markdown text and fenced ```` ```genui ```` programs.

    An unclosed fence at the end is a program still streaming (``closed`` is
    False); the host renders it with ``streaming=True`` and re-extracts on
    every chunk. Plain fences (code blocks) stay text.
    """
    if "```" not in text:
        # A reply with no fence at all is one prose block: skip splitting and
        # regex-matching every line, which hosts call once per streamed chunk.
        return [Segment("text", text)] if text else []
    segments: list[Segment] = []
    text_lines: list[str] = []
    ui_lines: list[str] | None = None

    def flush_text() -> None:
        if text_lines:
            segments.append(Segment("text", "\n".join(text_lines)))
            text_lines.clear()

    for line in text.splitlines():
        fence = _FENCE_RE.match(line.strip())
        if ui_lines is None:
            if fence and fence.group("lang"):
                flush_text()
                ui_lines = []
            else:
                text_lines.append(line)
        elif fence and not fence.group("lang"):
            segments.append(Segment("genui", "\n".join(ui_lines), closed=True))
            ui_lines = None
        else:
            ui_lines.append(line)
    if ui_lines is not None:
        # A closing fence that is still arriving (`` or `) is not program text:
        # it only becomes a fence on the next chunk. Dropping it keeps the
        # segment text a growing prefix of the previous one, so a host that
        # feeds the delta never has to reset the whole UI (and the user's state
        # with it) the moment the fence completes.
        if ui_lines and ui_lines[-1].strip() in ("`", "``"):
            ui_lines.pop()
        segments.append(Segment("genui", "\n".join(ui_lines), closed=False))
    else:
        flush_text()
    return segments
