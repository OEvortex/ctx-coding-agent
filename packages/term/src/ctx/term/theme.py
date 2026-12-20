"""vx color themes, ported from ``reff/src/core/shared/theme.zig``.

Two built-ins ship: ``vx-dark`` (default) and ``vx-light``. Every visual
value is an escape-slot name from the Zig theme so the Python UI can stay a
one-to-one port of vx's look.
"""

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
    """The board's own colours: its states, its tool families, its people.

    Separate from the general slots because a dashboard needs several accents at
    once (one per worker, one per kind of call) and state colours that stay true
    even in a theme whose ``green``/``red`` slots are deliberately monochrome.
    Every value is a foreground SGR sequence, empty when colour is off.
    """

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
    #: One colour per member, picked by name so it never moves between frames.
    people: tuple[str, ...]


def _c(number: int, *, bold: bool = False) -> str:
    """A 256-colour foreground, the form every terminal from the last decade has."""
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
    diff_added_style="\x1b[38;5;113m",
    diff_removed_style="\x1b[38;5;167m",
    diff_ctx_style="\x1b[38;5;245m",
    diff_added_marker_style="\x1b[38;5;113m",
    diff_removed_marker_style="\x1b[38;5;167m",
    approval_button_active_style="\x1b[48;5;255m\x1b[38;5;235m\x1b[1m",
    approval_button_inactive_style="\x1b[48;5;239m\x1b[38;5;255m",
    tooltip_style="\x1b[48;5;24m\x1b[38;5;255m",
    selected_completion_style="\x1b[1;38;5;255m",
    permission_auto_style="\x1b[38;5;252m",
    user_card_marker_style="\x1b[38;5;255m",
    user_card_accent_style="\x1b[38;5;252m",
    inline_code_open="\x1b[38;5;255m",
    inline_code_close="\x1b[39m",
    task_completed_open="\x1b[38;5;252m",
    tool_stdout_style="\x1b[38;5;245m",
    tool_stderr_style="\x1b[38;5;252m",
    link_style="\x1b[38;5;75m",
    syntax=SyntaxPalette(
        keyword_style="\x1b[38;5;252m",
        string_style="\x1b[38;5;250m",
        number_style="\x1b[38;5;250m",
        comment_style="\x1b[38;5;245m",
        function_style="\x1b[38;5;252m",
        variable_style="\x1b[38;5;252m",
        operator_style="\x1b[38;5;252m",
    ),
    swarm=SwarmPalette(
        accent=_c(111),
        working=_c(114),
        blocked=_c(214),
        waiting=_c(245),
        killed=_c(131),
        ok=_c(114),
        fail=_c(203),
        clock=_c(242),
        bash=_c(221),
        read=_c(111),
        edit=_c(114),
        search=_c(176),
        web=_c(80),
        task=_c(141),
        board=_c(109),
        tool=_c(245),
        people=_people(111, 179, 80, 174, 141, 108, 169, 186),
    ),
)

VX_LIGHT = Theme(
    name="vx-light",
    light=True,
    divider_style="\x1b[38;5;250m",
    hint_style="\x1b[38;5;235m",
    statusline_style="\x1b[38;5;241m",
    tag_style="\x1b[1;38;5;235m",
    subtitle_style="\x1b[1;38;5;235m",
    system_notice_label_style="\x1b[1;38;5;238m",
    system_notice_text_style="\x1b[38;5;241m",
    dim_style="\x1b[38;5;247m",
    warning_style="\x1b[38;5;238m",
    green_style="\x1b[38;5;238m",
    red_style="\x1b[38;5;238m",
    diff_added_style="\x1b[38;5;22m",
    diff_removed_style="\x1b[38;5;1m",
    diff_ctx_style="\x1b[38;5;243m",
    diff_added_marker_style="\x1b[38;5;22m",
    diff_removed_marker_style="\x1b[38;5;1m",
    approval_button_active_style="\x1b[48;5;236m\x1b[38;5;255m\x1b[1m",
    approval_button_inactive_style="\x1b[48;5;251m\x1b[38;5;237m",
    tooltip_style="\x1b[48;5;194m\x1b[38;5;235m",
    selected_completion_style="\x1b[1;38;5;235m",
    permission_auto_style="\x1b[38;5;238m",
    user_card_marker_style="\x1b[38;5;235m",
    user_card_accent_style="\x1b[38;5;238m",
    inline_code_open="\x1b[38;5;235m",
    inline_code_close="\x1b[39m",
    task_completed_open="\x1b[38;5;238m",
    tool_stdout_style="\x1b[38;5;245m",
    tool_stderr_style="\x1b[38;5;252m",
    link_style="\x1b[38;5;25m",
    syntax=SyntaxPalette(
        keyword_style="\x1b[38;5;238m",
        string_style="\x1b[38;5;241m",
        number_style="\x1b[38;5;241m",
        comment_style="\x1b[38;5;243m",
        function_style="\x1b[38;5;238m",
        variable_style="\x1b[38;5;238m",
        operator_style="\x1b[38;5;238m",
    ),
    swarm=SwarmPalette(
        accent=_c(25),
        working=_c(28),
        blocked=_c(166),
        waiting=_c(244),
        killed=_c(124),
        ok=_c(28),
        fail=_c(160),
        clock=_c(245),
        bash=_c(130),
        read=_c(25),
        edit=_c(28),
        search=_c(90),
        web=_c(30),
        task=_c(55),
        board=_c(95),
        tool=_c(244),
        people=_people(25, 130, 30, 95, 55, 22, 90, 136),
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
    """Whether animations should hold still.

    ``VX_REDUCED_MOTION`` (any non-empty value but
    ``0``/``false``/``off``) freeze spinners and slow the repaint ticker.
    """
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
    """Resolve the theme the way vx does: an explicit pin, then the terminal.

    ``VX_THEME`` accepts ``light``/``dark`` (or a theme name whose
    substring says which). Without a pin we follow ``COLORFGBG``, which many
    terminals export, and otherwise fall back to vx's dark default.
    ``NO_COLOR`` and ``TERM=dumb`` do not change the pick -- they suppress the
    color escapes at emission (see :func:`color_enabled`).
    """
    pin = (os.environ.get("VX_THEME") or "").strip().lower()
    if pin:
        if pin in ("light", "vx-light") or pin.endswith("-light"):
            return VX_LIGHT
        return VX_DARK
    fgbg = os.environ.get("COLORFGBG", "")
    if fgbg:
        try:
            bg = int(fgbg.split(";")[-1])
        except ValueError:
            return VX_DARK
        if bg >= 7:
            return VX_LIGHT
    return VX_DARK


_STYLE_FIELDS = tuple(
    f.name
    for f in fields(Theme)
    if f.name.endswith("_style") or f.name.endswith("_open") or f.name.endswith("_close")
)


def _plain(theme: Theme) -> Theme:
    """``theme`` with every style slot emptied: the no-color fallback.

    Renderers read ``theme.current().<slot>`` directly, so stripping at the
    theme -- not at each emission site -- is the only seam that reaches them
    all. ``syntax`` is a nested palette, emptied field by field.
    """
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
    _active = theme or resolve_theme()
    if not color_enabled():
        _active = _plain(_active)
    # Every block's rows carry the styles of the theme they were built with, so
    # switching palettes has to invalidate all of them, not just repaint.
    cache.bump_generation()
    return _active
