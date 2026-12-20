from __future__ import annotations

import os
from dataclasses import dataclass, fields, replace

from ctx.term import cache


@dataclass(frozen=True)
class SyntaxPalette:
    keyword_style: str
    string_style: str
    number_style: str
    comment_style: str
    function_style: str
    variable_style: str
    operator_style: str


@dataclass(frozen=True)
class SwarmPalette:
    accent: str
    working: str
    blocked: str
    waiting: str
    killed: str
    ok: str
    fail: str
    clock: str
    bash: str
    read: str
    edit: str
    search: str
    web: str
    task: str
    board: str
    tool: str
    people: tuple[str, ...]


def _c(number: int, *, bold: bool = False) -> str:
    return f"\x1b[{'1;' if bold else ''}38;5;{number}m"


def _people(*numbers: int) -> tuple[str, ...]:
    return tuple(_c(number) for number in numbers)


@dataclass(frozen=True)
class Theme:
    name: str
    light: bool

    divider_style: str
    hint_style: str
    statusline_style: str
    tag_style: str
    subtitle_style: str
    system_notice_label_style: str
    system_notice_text_style: str
    dim_style: str
    warning_style: str
    green_style: str
    red_style: str
    diff_added_style: str
    diff_removed_style: str
    diff_ctx_style: str
    diff_added_marker_style: str
    diff_removed_marker_style: str
    approval_button_active_style: str
    approval_button_inactive_style: str
    tooltip_style: str
    selected_completion_style: str
    permission_auto_style: str
    user_card_marker_style: str
    user_card_accent_style: str
    inline_code_open: str
    inline_code_close: str
    task_completed_open: str
    tool_stdout_style: str
    tool_stderr_style: str
    link_style: str
    syntax: SyntaxPalette
    swarm: SwarmPalette


VX_DARK = Theme(
    name="vx-dark",
    light=False,
    divider_style="\x1b[38;5;240m",
    hint_style="\x1b[38;5;255m",
    statusline_style="\x1b[38;5;245m",
    tag_style="\x1b[1;38;5;255m",
    subtitle_style="\x1b[1;38;5;255m",
    system_notice_label_style="\x1b[1;38;5;252m",
    system_notice_text_style="\x1b[38;5;250m",
    dim_style="\x1b[38;5;245m",
    warning_style="\x1b[38;5;252m",
    green_style="\x1b[38;5;252m",
    red_style="\x1b[38;5;252m",
    diff_added_style="\x1b[38;5;114m",
    diff_removed_style="\x1b[38;5;167m",
    diff_ctx_style="\x1b[38;5;245m",
    diff_added_marker_style="\x1b[38;5;114m",
    diff_removed_marker_style="\x1b[38;5;167m",
    approval_button_active_style="\x1b[48;5;252m\x1b[38;5;234m\x1b[1m",
    approval_button_inactive_style="\x1b[48;5;238m\x1b[38;5;250m",
    tooltip_style="\x1b[48;5;23m\x1b[38;5;255m",
    selected_completion_style="\x1b[1;38;5;255m",
    permission_auto_style="\x1b[38;5;252m",
    user_card_marker_style="\x1b[38;5;255m",
    user_card_accent_style="\x1b[38;5;250m",
    inline_code_open="\x1b[38;5;255m",
    inline_code_close="\x1b[39m",
    task_completed_open="\x1b[38;5;252m",
    tool_stdout_style="\x1b[38;5;245m",
    tool_stderr_style="\x1b[38;5;252m",
    link_style="\x1b[38;5;117m",
    syntax=SyntaxPalette(
        keyword_style="\x1b[38;5;250m",
        string_style="\x1b[38;5;247m",
        number_style="\x1b[38;5;247m",
        comment_style="\x1b[38;5;243m",
        function_style="\x1b[38;5;252m",
        variable_style="\x1b[38;5;252m",
        operator_style="\x1b[38;5;248m",
    ),
    swarm=SwarmPalette(
        accent=_c(117),
        working=_c(114),
        blocked=_c(215),
        waiting=_c(244),
        killed=_c(203),
        ok=_c(114),
        fail=_c(203),
        clock=_c(243),
        bash=_c(179),
        read=_c(111),
        edit=_c(114),
        search=_c(169),
        web=_c(80),
        task=_c(141),
        board=_c(174),
        tool=_c(244),
        people=_people(111, 179, 80, 174, 141, 108, 169, 186),
    ),
)

_active: Theme = VX_DARK


def current() -> Theme:
    return _active


def color_enabled() -> bool:
    """Whether the terminal should get SGR colour at all.

    ``FORCE_COLOR``/``CLICOLOR_FORCE`` win over everything (any non-empty
    value but ``0``), then a non-empty ``NO_COLOR`` (no-color.org ignores an
    empty one), then ``TERM=dumb``. There is no ``isatty`` test here: whether
    stdout is a terminal is the host's call, not the palette's.
    """
    for name in ("FORCE_COLOR", "CLICOLOR_FORCE"):
        value = os.environ.get(name, "").strip()
        if value and value != "0":
            return True
    if os.environ.get("NO_COLOR", "").strip():
        return False
    return os.environ.get("TERM", "").strip().lower() != "dumb"


def reduced_motion() -> bool:
    value = next(
        (
            raw.strip().lower()
            for raw in (os.environ.get("VX_REDUCED_MOTION"),)
            if raw and raw.strip()
        ),
        "",
    )
    return bool(value) and value not in ("0", "false", "off", "no")


def resolve_theme() -> Theme:
    return VX_DARK


_STYLE_FIELDS = tuple(
    f.name
    for f in fields(Theme)
    if f.name.endswith("_style") or f.name.endswith("_open") or f.name.endswith("_close")
)


def _plain(theme: Theme) -> Theme:
    return replace(
        theme,
        **{name: "" for name in _STYLE_FIELDS},
        syntax=replace(theme.syntax, **{f.name: "" for f in fields(theme.syntax)}),
        swarm=replace(
            replace(theme.swarm, **{f.name: "" for f in fields(theme.swarm)}), people=()
        ),
    )


def apply_theme(theme: Theme | None = None) -> Theme:
    global _active
    _active = theme or VX_DARK
    if not color_enabled():
        _active = _plain(_active)
    cache.bump_generation()
    return _active
