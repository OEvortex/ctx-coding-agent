"""The compacted-context card: a compaction's handoff in the recap box.

Both compaction paths draw here: the harness's own overflow/forced
compaction (``CompactionStartEvent`` → ``CompactionProgressEvent`` →
``CompactionEndEvent``) and ``/compact`` (`compact_now` with an
``on_progress`` callback). While the summary is being written, progress
events carry the text accumulated so far and the body streams it through
the same markdown engine a reply uses (with the section checklist until
the first text lands, or on a harness too old to send text); when it
finishes, the same rendering settles as the finished handoff.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from ctx.code.tui import panels as _panels
from ctx.code.tui.blocks.recap import FRAMES, MIN_WIDTH, SLACK, RecapCard
from ctx.term import ansi, markdown, theme

#: Cells in the usage bar: enough to read as a bar, short enough to leave
#: the exact counts legible beside it.
USAGE_BAR_CELLS = 20


def _k(tokens: int) -> str:
    """``194250`` as ``194.2k``: one decimal, like the metrics line in the mock."""
    return f"{tokens / 1000:.1f}k"


@dataclass
class CompactionCard(RecapCard):
    """``╭─ ▦ SUMMARY: COMPACTED CONTEXT ─── -170.1k tokens ─╮`` with the handoff inside.

    ```text
    ╭─ ▦ SUMMARY: COMPACTED CONTEXT ─────── -170.1k tokens ─╮
    │ 1. Objective & Constraints
    │ • Finish background-task resume. Constraint, verbatim: "Keep model
    │   notices; remove only the user-facing completion toast."
    │
    │ Metrics: 194.2k → 24.1k tokens (12.4% retained · 87.6% reduction)
    │ Usage:   [██░░░░░░░░░░░░░░░░░░] 24,150 / 200,000 used · 12% of window
    ╰─ compacted in 7.0s ────────────────────────────────────╯
    ```

    ``before``/``window`` arrive with the start event (or the app's context
    counters for ``/compact``); ``after`` and ``text`` land with the end
    event. A zero ``before`` (a card replayed from a resumed session, where
    the entry's token counts are not in the message list) suppresses the
    metrics and usage rows rather than inventing figures.
    """

    compacting: bool = True
    aborted: bool = False
    #: Why it aborted, shown as the body when ``aborted``.
    reason: str = ""
    before: int = 0
    after: int | None = None
    window: int = 0
    chars: int = 0
    #: The 12 mandated sections, supplied by the caller (the app imports
    #: them lazily with the event types, keeping boot off ctx.core).
    sections: tuple[tuple[int, str], ...] = field(default_factory=tuple)
    sections_started: tuple[tuple[int, str], ...] = field(default_factory=tuple)
    elapsed: float | None = None
    trigger: str = ""
    kind: str = "compaction"

    def _title(self) -> str:
        t = theme.current()
        if self.compacting:
            index = (
                0
                if theme.reduced_motion()
                else int((time.monotonic() - self.started) * 10) % len(FRAMES)
            )
            glyph = f"{t.tag_style}{FRAMES[index]}{ansi.RESET}"
        elif self.aborted:
            glyph = f"{t.red_style}✗{ansi.RESET}"
        else:
            glyph = f"{t.tag_style}▦{ansi.RESET}"
        return f"{glyph} {ansi.BOLD}SUMMARY: COMPACTED CONTEXT{ansi.RESET}"

    def cacheable(self) -> bool:
        # The spinner turns on a clock while writing, as a drafting recap does.
        return not self.compacting

    def _used_now(self) -> int:
        """Tokens in context now: ``after`` once settled, ``before`` until then."""
        if not self.compacting and self.after is not None:
            return self.after
        return self.before

    def _checklist(self, inner: int) -> list[str]:
        """Sections started so far (✓) over the ones still to write (dim)."""
        t = theme.current()
        started = {num for num, _title in self.sections_started}
        out: list[str] = []
        for num, title in self.sections:
            label = ansi.clip_ellipsis(f"{num}. {title}", inner)
            if num in started:
                out.append(f"{t.tag_style}✓{ansi.RESET} {ansi.BOLD}{label}{ansi.RESET}")
            else:
                out.append(f"{t.dim_style}· {label}{ansi.RESET}")
        return out

    def _streamed_body(self, inner: int) -> list[str]:
        """The handoff so far, caret on the line still being written."""
        text = self.text + ("▏" if self.text and not self.text.endswith("\n") else "")
        return markdown.render(text, inner, streaming=True)

    def _aborted_body(self, inner: int) -> list[str]:
        text = self.reason or "unknown error"
        return [f"{theme.current().dim_style}{row}{ansi.RESET}" for row in ansi.wrap(text, inner)]

    def _metrics(self) -> str:
        t = theme.current()
        if self.compacting:
            head = (
                f"{t.diff_removed_style}{_k(self.before)}{ansi.RESET} tokens in context"
                if self.before
                else "writing summary"
            )
            if self.chars:
                head += f" {t.dim_style}· {self.chars:,} chars written{ansi.RESET}"
            return f"{ansi.BOLD}Metrics:{ansi.RESET} {head}"
        used = self.after or 0
        retained = used / self.before * 100 if self.before else 0.0
        return (
            f"{ansi.BOLD}Metrics:{ansi.RESET} "
            f"{t.diff_removed_style}{_k(self.before)}{ansi.RESET} → "
            f"{t.diff_added_style}{_k(used)}{ansi.RESET} tokens "
            f"({retained:.1f}% retained · {100 - retained:.1f}% reduction)"
        )

    def _usage(self) -> str:
        t = theme.current()
        used = self._used_now()
        filled = min(
            USAGE_BAR_CELLS,
            max(0, round(used / self.window * USAGE_BAR_CELLS)) if self.window else 0,
        )
        bar = (
            f"{t.tag_style}{ansi.repeat('█', filled)}"
            f"{t.dim_style}{ansi.repeat('░', USAGE_BAR_CELLS - filled)}{ansi.RESET}"
        )
        pct = used / self.window * 100 if self.window else 0.0
        return (
            f"{ansi.BOLD}Usage:{ansi.RESET}   [{bar}] {used:,} / {self.window:,} used "
            f"{t.dim_style}· {pct:.0f}% of window{ansi.RESET}"
        )

    def _right(self) -> str:
        if self.aborted:
            return "aborted"
        if self.compacting:
            return {
                "overflow": "auto · overflow",
                "compact": "auto · forced",
                "manual": "manual · /compact",
            }.get(self.trigger, self.trigger)
        if self.before and self.after is not None:
            return f"-{_k(self.before - self.after)} tokens"
        return ""

    def rows(self, width: int) -> list[str]:
        box = max(MIN_WIDTH, width - SLACK)
        inner = max(1, box - 4)
        t = theme.current()
        if self.aborted:
            body = self._aborted_body(inner)
        elif self.compacting:
            body = (
                self._streamed_body(inner)
                if self.text.strip()
                else (self._checklist(inner) or [f"{t.dim_style}writing summary…{ansi.RESET}"])
            )
        else:
            body = markdown.render(self.text, inner) or [
                f"{t.dim_style}no summary text{ansi.RESET}"
            ]
        out = [
            _panels._ruled("╭─ ", self._title(), self._right(), box),
            *(self._cell(row, box) for row in body),
        ]
        # Metrics/usage ride under the body, as in the demo card: a blank
        # separator row, then the figures. An aborted compaction has no
        # figures worth showing, and a replayed card has no counts at all.
        if not self.aborted and (self.compacting or self.before):
            out.append(self._cell("", box))
            out.append(self._cell(self._metrics(), box))
            if self.window and self._used_now():
                out.append(self._cell(self._usage(), box))
        if self.compacting:
            total = len(self.sections)
            done = len(self.sections_started)
            foot = f"{done}/{total} sections" if total else "writing summary…"
            if self.started:
                # Tick with the repaint the ticker drives: a summarizer
                # still waiting on its first token reads as working, not hung.
                foot += f" · {max(0.0, time.monotonic() - self.started):.0f}s"
        elif not self.aborted and self.elapsed is not None:
            foot = f"compacted in {self.elapsed:.1f}s"
        else:
            foot = ""
        out.append(self._foot(foot, box))
        return out
