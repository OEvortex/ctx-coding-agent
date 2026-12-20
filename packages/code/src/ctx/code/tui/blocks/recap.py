"""The session recap: where you left off, in the frame vx already owns.

A recap is the one block that is not part of the run -- it is a note about the
session, written between turns. Drawing it in the same box as ``/usage`` and
the terminal drawer makes that read at a glance: the rules carry the title, the
reason it appeared and the change totals, so the body is spent on prose.

The body goes through the markdown renderer, so a recap reads like a reply
rather than a report, and the box is two columns short of the transcript so it
never touches the panel's rule.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from ctx.code.tui.blocks.base import Block
from ctx.term import ansi, chrome, markdown, theme

#: The box is this much narrower than the transcript it sits in.
SLACK = 2
#: A box narrower than this has no room for a rule and a corner.
MIN_WIDTH = 24
#: What the spinner turns while the draft is being written.
FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


@dataclass
class RecapCard(Block):
    """``╭─ ✦ recap ─── you asked ─╮`` with the summary inside.

    ``note`` is the why: ``you asked`` for ``/recap``, or how long the session
    was quiet before drafting one. ``drafting`` draws the same box mid-flight,
    so the card does not change shape when the text lands.
    """

    text: str = ""
    note: str = ""
    files: int = 0
    added: int = 0
    removed: int = 0
    drafting: bool = False
    #: When the draft started, so the spinner moves while the call runs.
    started: float = 0.0
    kind: str = "recap"

    def _title(self) -> str:
        t = theme.current()
        if self.drafting:
            index = (
                0
                if theme.reduced_motion()
                else int((time.monotonic() - self.started) * 10) % len(FRAMES)
            )
            return f"{t.dim_style}{FRAMES[index]}{ansi.RESET} recap"
        return f"{t.tag_style}✦{ansi.RESET} {ansi.BOLD}recap{ansi.RESET}"

    def cacheable(self) -> bool:
        # The drafting box turns a spinner on the clock, so it cannot be held
        # still by the row cache; the settled card can.
        return not self.drafting

    def _facts(self) -> str:
        """``edited 2 files · +130 -20``: the totals, in a diff's two colours."""
        if not self.files:
            return ""
        t = theme.current()
        noun = "file" if self.files == 1 else "files"
        out = f"{t.dim_style}edited {self.files} {noun} · {ansi.RESET}"
        out += f"{t.diff_added_style}+{self.added}{ansi.RESET}"
        if self.removed:
            out += f" {t.diff_removed_style}-{self.removed}{ansi.RESET}"
        return out

    @staticmethod
    def _inner(text: str, width: int) -> str:
        """The cells between the walls: one-space inset, clipped and padded."""
        budget = max(1, width - 4)
        return f" {ansi.pad(ansi.clip(text, budget), budget)} "

    def rows(self, width: int) -> list[str]:
        box = max(MIN_WIDTH, width - SLACK)
        if self.drafting:
            note = self.note or "drafting"
            body = [
                self._inner(f"{theme.current().dim_style}reading the session…{ansi.RESET}", box)
            ]
            return chrome.box(body, box, title=self._title(), right=note, note_share=2)
        inner = max(1, box - 4)
        body = markdown.render(self.text, inner) or [""]
        return chrome.box(
            [self._inner(row, box) for row in body],
            box,
            title=self._title(),
            right=self.note,
            foot=self._facts() or None,
            note_share=2,
        )
