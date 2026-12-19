"""Click handling: mapping a frame position back to a member, channel or ask."""

from __future__ import annotations

import re

from ctx.term import ansi

from .board import SwarmBoard
from .view import MemberView

MENTION_RE = re.compile(r"(@#?[A-Za-z0-9][A-Za-z0-9_-]*|@all)")


def _select_member(board: SwarmBoard, member: MemberView) -> None:
    """Click a member (name or any line of its card) -> select it, toggle open."""
    ordered = board.view.ordered()
    for index, candidate in enumerate(ordered):
        if candidate.name == member.name:
            board.selected = index
            break
    board.open_member = "" if board.open_member == member.name else member.name
    board.focus = "roster"


def _name_token_at(text: str, x: int, ordered: list[MemberView]) -> MemberView | None:
    """A member whose name (bare or ``@name``) sits under column ``x``."""
    for member in sorted(ordered, key=lambda m: len(m.name), reverse=True):
        name = member.name
        for needle in ("@" + name, name):
            start = text.find(needle)
            while start != -1:
                if start <= x - 1 < start + len(needle):
                    return member
                start = text.find(needle, start + 1)
    return None


def _member_for_row(
    frame: list[str], ordered: list[MemberView], roster_w: int, row: int
) -> MemberView | None:
    """The member whose roster card occupies rendered row ``row``."""
    starts: list[tuple[int, MemberView]] = []
    for idx, line in enumerate(frame):
        left = ansi.strip_ansi(line)[:roster_w]
        for member in ordered:
            if member.name in left:
                starts.append((idx, member))
                break
    starts.sort(key=lambda item: item[0])
    for i, (srow, member) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(frame)
        if srow <= row < end:
            return member
    return None


def _channel_at(text: str, x: int) -> str | None:
    """A ``#channel`` chip under column ``x``."""
    for match in re.finditer(r"#(\S+)", text):
        if match.start() <= x - 1 < match.end():
            return match.group(1)
    return None


def _ask_click(board: SwarmBoard, frame: list[str], x: int, y: int) -> str | None:
    """Click an ask chip (1/2/3) -> answer; click the chips line -> confirm."""
    if board.ask is None or not frame:
        return None
    last = len(frame)
    if y - 1 == last - 2:  # the chips line in the ask band
        text = ansi.strip_ansi(frame[last - 2])
        for match in re.finditer(r"[123]\s.*?(?=\s{3,}|$)", text):
            if match.start() <= x - 1 < match.end():
                return board.key(match.group(0)[0])
        return board.key("enter")
    return None
