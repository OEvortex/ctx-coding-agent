"""Styled cards for the ``/share`` commands."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from ctx.code.tui.blocks.base import Block
from ctx.term import ansi, chrome, theme

SLACK = 2
MIN_WIDTH = 28
FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
BAR_FILLED = "█"
BAR_EMPTY = "░"


def _inner(text: str, width: int) -> str:
    budget = max(1, width - 4)
    return f" {ansi.pad(ansi.clip(text, budget), budget)} "


def _tone_style(t: theme.Theme, tone: str) -> str:
    return {
        "ok": t.green_style,
        "warn": t.warning_style,
        "bad": t.red_style,
        "dim": t.dim_style,
    }.get(tone, t.system_notice_text_style)


@dataclass
class ShareCard(Block):
    """A boxed report card for a share action."""

    title: str = "share"
    subtitle: str = ""
    items: list[tuple[str, str, str]] = field(default_factory=list)
    foot: str = ""
    kind: str = "notice"

    def rows(self, width: int) -> list[str]:
        t = theme.current()
        box = max(MIN_WIDTH, width - SLACK)
        inner = max(1, box - 4)
        label_width = max((ansi.width(label) for label, _value, _tone in self.items), default=0)
        label_col = min(label_width + 2, max(14, inner // 2))
        body: list[str] = []
        for label, value, tone in self.items:
            label_text = ansi.clip_ellipsis(label, max(1, label_col - 1))
            if value:
                room = max(1, inner - label_col - 1)
                value_text = ansi.clip_ellipsis(value, room)
                row = (
                    f"{ansi.pad(label_text, label_col)} "
                    f"{_tone_style(t, tone)}{value_text}{ansi.RESET}"
                )
            else:
                row = f"{_tone_style(t, tone)}{ansi.clip_ellipsis(label, inner)}{ansi.RESET}"
            body.append(_inner(row, box))
        if not body:
            body = [_inner(f"{t.dim_style}nothing to show{ansi.RESET}", box)]
        title = f"{t.tag_style}✦{ansi.RESET} {ansi.BOLD}{self.title}{ansi.RESET}"
        return chrome.box(
            body, box, title=title, right=self.subtitle, foot=self.foot or None, note_share=2
        )


@dataclass
class ShareProgress(Block):
    """A live progress box while a share action runs."""

    action: str = "share"
    detail: str = ""
    current: int = 0
    total: int = 0
    started: float = 0.0
    kind: str = "notice"

    def cacheable(self) -> bool:
        return False

    def _title(self) -> str:
        t = theme.current()
        index = (
            0
            if theme.reduced_motion()
            else int((time.monotonic() - self.started) * 10) % len(FRAMES)
        )
        return (
            f"{t.dim_style}{FRAMES[index]}{ansi.RESET} "
            f"{ansi.BOLD}share{ansi.RESET} {t.dim_style}·{ansi.RESET} {self.action}"
        )

    def rows(self, width: int) -> list[str]:
        t = theme.current()
        box = max(MIN_WIDTH, width - SLACK)
        inner = max(1, box - 4)
        lines: list[str] = []
        if self.total > 0:
            bar_w = max(8, min(28, inner - 18))
            filled = max(0, min(bar_w, round(bar_w * self.current / self.total)))
            bar = (
                f"{t.green_style}{BAR_FILLED * filled}{ansi.RESET}"
                f"{t.dim_style}{BAR_EMPTY * (bar_w - filled)}{ansi.RESET}"
            )
            pct = f"{round(100 * self.current / self.total):3d}%"
            lines.append(
                f"{bar}  {ansi.BOLD}{self.current}/{self.total}{ansi.RESET} "
                f"{t.dim_style}{pct}{ansi.RESET}"
            )
        else:
            lines.append(f"{t.dim_style}working…{ansi.RESET}")
        if self.detail:
            lines.append(
                f"{t.system_notice_text_style}{ansi.clip_ellipsis(self.detail, inner)}{ansi.RESET}"
            )
        elapsed = f"{max(0.0, time.monotonic() - self.started):.1f}s" if self.started else ""
        right = f"{self.current}/{self.total}" if self.total else ""
        return chrome.box(
            [_inner(row, box) for row in lines],
            box,
            title=self._title(),
            right=right,
            foot=elapsed or None,
            note_share=2,
        )
