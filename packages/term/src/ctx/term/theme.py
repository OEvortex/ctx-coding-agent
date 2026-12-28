"""vx color themes, ported from ``reff/src/core/shared/theme.zig``.

Two built-ins ship: ``vx-dark`` (default) and ``vx-light``. Every visual
value is an escape-slot name from the Zig theme so the Python UI can stay a
one-to-one port of vx's look.
"""

from __future__ import annotations

import contextlib
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, fields, replace
from typing import Any

from ctx.term import cache
from ctx.term.utility import Escape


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
    return Escape.SGR.format(f"{'1;' if bold else ''}38;5;{number}")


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
    #: Diff row backdrops and the line-number column. Defaulted so a host's
    #: own ``Theme(...)`` keeps building; ``""`` means "no opinion" and the
    #: diff renderer falls back to its own tints and ``dim_style``.
    diff_added_bg_style: str = ""
    diff_removed_bg_style: str = ""
    diff_gutter_style: str = ""


VX_DARK = Theme(
    name="vx-dark",
    light=False,
    divider_style=Escape.SGR.format("38;5;240"),
    hint_style=Escape.SGR.format("38;5;255"),
    statusline_style=Escape.SGR.format("38;5;245"),
    tag_style=Escape.SGR.format("1;38;5;255"),
    subtitle_style=Escape.SGR.format("1;38;5;255"),
    system_notice_label_style=Escape.SGR.format("1;38;5;252"),
    system_notice_text_style=Escape.SGR.format("38;5;250"),
    dim_style=Escape.SGR.format("38;5;245"),
    warning_style=Escape.SGR.format("38;5;252"),
    green_style=Escape.SGR.format("38;5;252"),
    red_style=Escape.SGR.format("38;5;252"),
    diff_added_style=Escape.SGR.format("38;5;114"),
    diff_removed_style=Escape.SGR.format("38;5;167"),
    diff_ctx_style=Escape.SGR.format("38;5;245"),
    diff_added_marker_style=Escape.SGR.format("38;5;114"),
    diff_removed_marker_style=Escape.SGR.format("38;5;167"),
    approval_button_active_style=Escape.SGR.format("48;5;252")
    + Escape.SGR.format("38;5;234")
    + Escape.SGR.format("1"),
    approval_button_inactive_style=Escape.SGR.format("48;5;238") + Escape.SGR.format("38;5;250"),
    tooltip_style=Escape.SGR.format("48;5;23") + Escape.SGR.format("38;5;255"),
    selected_completion_style=Escape.SGR.format("1;38;5;255"),
    permission_auto_style=Escape.SGR.format("38;5;252"),
    user_card_marker_style=Escape.SGR.format("38;5;255"),
    user_card_accent_style=Escape.SGR.format("38;5;250"),
    inline_code_open=Escape.SGR.format("38;5;255"),
    inline_code_close=Escape.SGR.format("39"),
    task_completed_open=Escape.SGR.format("38;5;252"),
    tool_stdout_style=Escape.SGR.format("38;5;245"),
    tool_stderr_style=Escape.SGR.format("38;5;252"),
    link_style=Escape.SGR.format("38;5;117"),
    syntax=SyntaxPalette(
        keyword_style=Escape.SGR.format("38;5;141"),
        string_style=Escape.SGR.format("38;5;114"),
        number_style=Escape.SGR.format("38;5;215"),
        comment_style=Escape.SGR.format("38;5;243"),
        function_style=Escape.SGR.format("38;5;117"),
        variable_style=Escape.SGR.format("38;5;252"),
        operator_style=Escape.SGR.format("38;5;245"),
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
    diff_added_bg_style=Escape.SGR.format("48;2;22;52;32"),
    diff_removed_bg_style=Escape.SGR.format("48;2;58;24;28"),
    diff_gutter_style=Escape.SGR.format("38;5;245"),
)

VX_LIGHT = Theme(
    name="vx-light",
    light=True,
    divider_style=Escape.SGR.format("38;5;250"),
    hint_style=Escape.SGR.format("38;5;235"),
    statusline_style=Escape.SGR.format("38;5;241"),
    tag_style=Escape.SGR.format("1;38;5;235"),
    subtitle_style=Escape.SGR.format("1;38;5;235"),
    system_notice_label_style=Escape.SGR.format("1;38;5;238"),
    system_notice_text_style=Escape.SGR.format("38;5;241"),
    dim_style=Escape.SGR.format("38;5;247"),
    warning_style=Escape.SGR.format("38;5;238"),
    green_style=Escape.SGR.format("38;5;238"),
    red_style=Escape.SGR.format("38;5;238"),
    diff_added_style=Escape.SGR.format("38;5;22"),
    diff_removed_style=Escape.SGR.format("38;5;1"),
    diff_ctx_style=Escape.SGR.format("38;5;243"),
    diff_added_marker_style=Escape.SGR.format("38;5;22"),
    diff_removed_marker_style=Escape.SGR.format("38;5;1"),
    approval_button_active_style=Escape.SGR.format("48;5;236")
    + Escape.SGR.format("38;5;255")
    + Escape.SGR.format("1"),
    approval_button_inactive_style=Escape.SGR.format("48;5;251") + Escape.SGR.format("38;5;237"),
    tooltip_style=Escape.SGR.format("48;5;194") + Escape.SGR.format("38;5;235"),
    selected_completion_style=Escape.SGR.format("1;38;5;235"),
    permission_auto_style=Escape.SGR.format("38;5;238"),
    user_card_marker_style=Escape.SGR.format("38;5;235"),
    user_card_accent_style=Escape.SGR.format("38;5;238"),
    inline_code_open=Escape.SGR.format("38;5;235"),
    inline_code_close=Escape.SGR.format("39"),
    task_completed_open=Escape.SGR.format("38;5;238"),
    tool_stdout_style=Escape.SGR.format("38;5;245"),
    tool_stderr_style=Escape.SGR.format("38;5;252"),
    link_style=Escape.SGR.format("38;5;25"),
    syntax=SyntaxPalette(
        keyword_style=Escape.SGR.format("38;5;91"),
        string_style=Escape.SGR.format("38;5;28"),
        number_style=Escape.SGR.format("38;5;130"),
        comment_style=Escape.SGR.format("38;5;243"),
        function_style=Escape.SGR.format("38;5;25"),
        variable_style=Escape.SGR.format("38;5;235"),
        operator_style=Escape.SGR.format("38;5;240"),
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
    diff_added_bg_style=Escape.SGR.format("48;2;227;245;230"),
    diff_removed_bg_style=Escape.SGR.format("48;2;251;228;230"),
    diff_gutter_style=Escape.SGR.format("38;5;247"),
)


def _fg(hex_color: str, *, bold: bool = False) -> str:
    """A 24-bit foreground SGR sequence from ``#rrggbb``."""
    value = (hex_color or "").lstrip("#")
    if len(value) != 6:
        return Escape.SGR.format("1") if bold else ""
    try:
        r, g, b = (int(value[i : i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return Escape.SGR.format("1") if bold else ""
    code = f"1;38;2;{r};{g};{b}" if bold else f"38;2;{r};{g};{b}"
    return Escape.SGR.format(code)


def _bg(hex_color: str) -> str:
    value = (hex_color or "").lstrip("#")
    if len(value) != 6:
        return ""
    try:
        r, g, b = (int(value[i : i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return ""
    return Escape.BG_TRUE.format(r, g, b)


def _luminance(hex_color: str) -> float:
    value = (hex_color or "").lstrip("#")
    if len(value) != 6:
        return 0.0
    try:
        r, g, b = (int(value[i : i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return 0.0
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _filled(color: str) -> str:
    """A background fill with readable text, on either side of the brightness line."""
    background = _bg(color)
    if not background:
        return ""
    return background + (_fg("#101010") if _luminance(color) > 0.5 else _fg("#ffffff"))


#: Optional host hooks that supply extra named palettes. The toolkit ships vx's
#: two built-ins; an application can register its own theme registry so folio
#: themes appear in ``/themes`` without this module importing that application.
_theme_source: Callable[[str], dict[str, Any] | None] | None = None
_theme_listing: Callable[[], Iterable[tuple[str, str]]] | None = None


def set_theme_source(
    lookup: Callable[[str], dict[str, Any] | None] | None,
    listing: Callable[[], Iterable[tuple[str, str]]] | None = None,
) -> None:
    """Teach the theme layer where named palettes live.

    ``lookup`` maps a theme id to a ``colors`` mapping (the same slots vx uses);
    ``listing`` returns ``(id, label)`` pairs for a picker. Both are optional so
    the toolkit keeps working with only its built-ins.
    """
    global _theme_source, _theme_listing
    _theme_source = lookup
    _theme_listing = listing


def make_theme(theme_id: str, colors: dict[str, Any]) -> Theme | None:
    """Build a vx theme from a host palette, or ``None`` when it names nothing.

    vx keeps its slot names (divider, dim, selected completion...), so a host
    theme's colors map onto them by role. The result keeps vx's layout and swaps
    the palette, which is what ``/themes`` switches.
    """
    if not colors:
        return None

    def role(name: str, fallback: str) -> str:
        value = colors.get(name)
        return value if isinstance(value, str) and value else fallback

    fg = role("fg", "#e5e7eb")
    dim = role("dim", "#6b7280")
    muted = role("muted", dim)
    accent = role("accent", fg)
    title = role("title", accent)
    error = role("error", fg)
    success = role("success", role("diff_added", fg))
    notice = role("notice", muted)
    border = role("border", dim)
    syntax = colors.get("syntax") or {}
    light = _luminance(role("bg", "#000000")) > 0.5
    # A host theme names its own tints when it wants them; the defaults are the
    # vx-dark/vx-light values, keyed off the background's brightness.
    added_bg = role("diff_added_bg", "#e3f5e6" if light else "#163420")
    removed_bg = role("diff_removed_bg", "#fbe4e6" if light else "#3a181c")

    return Theme(
        name=theme_id,
        light=light,
        divider_style=_fg(border),
        hint_style=_fg(fg),
        statusline_style=_fg(muted),
        tag_style=_fg(fg, bold=True),
        subtitle_style=_fg(fg, bold=True),
        system_notice_label_style=_fg(title, bold=True),
        system_notice_text_style=_fg(muted),
        dim_style=_fg(muted),
        warning_style=_fg(notice),
        green_style=_fg(success),
        red_style=_fg(error),
        diff_added_style=_fg(role("diff_added", "#00c853")),
        diff_removed_style=_fg(role("diff_removed", "#ff1744")),
        diff_ctx_style=_fg(muted),
        diff_added_marker_style=_fg(role("diff_added", "#00c853")),
        diff_removed_marker_style=_fg(role("diff_removed", "#ff1744")),
        approval_button_active_style=_bg(fg) + _fg(role("bg", "#000000")) + Escape.SGR.format("1"),
        approval_button_inactive_style=_bg(border) + _fg(fg),
        tooltip_style=_filled(accent),
        selected_completion_style=_fg(role("selected", accent), bold=True),
        permission_auto_style=_fg(success),
        user_card_marker_style=_fg(accent),
        user_card_accent_style=_fg(title),
        inline_code_open=_fg(role("markdown_code", accent)),
        inline_code_close=Escape.SGR.format("39"),
        task_completed_open=_fg(success),
        tool_stdout_style=_fg(muted),
        tool_stderr_style=_fg(error),
        link_style=_fg(role("info", accent)),
        syntax=SyntaxPalette(
            keyword_style=_fg(syntax.get("keyword") or accent, bold=True),
            string_style=_fg(syntax.get("string") or success),
            number_style=_fg(syntax.get("number") or notice),
            comment_style=_fg(syntax.get("comment") or muted),
            function_style=_fg(syntax.get("function") or title),
            variable_style=_fg(syntax.get("variable") or fg),
            operator_style=_fg(syntax.get("operator") or muted),
        ),
        # The board needs more than one accent at a time; a ctx theme names its
        # roles, not its tool families, so the families borrow the roles most
        # like them and the people borrow the accents.
        swarm=SwarmPalette(
            accent=_fg(accent),
            working=_fg(success),
            blocked=_fg(notice),
            waiting=_fg(muted),
            killed=_fg(error),
            ok=_fg(success),
            fail=_fg(error),
            clock=_fg(muted),
            bash=_fg(role("warning", notice)),
            read=_fg(role("info", accent)),
            edit=_fg(role("diff_added", success)),
            search=_fg(role("markdown_code", accent)),
            web=_fg(role("info", accent)),
            task=_fg(title),
            board=_fg(role("notice", muted)),
            tool=_fg(muted),
            people=(_fg(accent), _fg(title), _fg(success), _fg(role("info", accent))),
        ),
        diff_added_bg_style=_bg(added_bg),
        diff_removed_bg_style=_bg(removed_bg),
        diff_gutter_style=_fg(muted),
    )


def list_themes() -> list[tuple[str, str]]:
    """vx's two palettes plus every host theme ``/themes`` can switch to."""
    options: list[tuple[str, str]] = [(VX_DARK.name, "vx dark"), (VX_LIGHT.name, "vx light")]
    if _theme_listing is not None:
        with contextlib.suppress(Exception):
            options.extend(_theme_listing())
    return options


def apply_named(name: str) -> Theme:
    """Switch to ``vx-dark``, ``vx-light`` or a host-registered theme id."""
    lowered = (name or "").strip().lower()
    if lowered in ("dark", "vx-dark", "default", ""):
        return apply_theme(VX_DARK)
    if lowered in ("light", "vx-light"):
        return apply_theme(VX_LIGHT)
    built: Theme | None = None
    if _theme_source is not None:
        with contextlib.suppress(Exception):
            colors = _theme_source(lowered)
            if colors:
                built = make_theme(lowered, colors)
    if built is None:
        raise ValueError(f"Unknown theme: {name}")
    return apply_theme(built)


_active: Theme = VX_DARK


def current() -> Theme:
    return _active


def style(role: str, *, bold: bool = False) -> str:
    """The SGR for ``role``, optionally bold: ``theme.style("dim_style", bold=True)``.

    Consumers used to prefix bold SGR to a slot by hand, which then showed
    up as bold text on a no-colour terminal. An emptied slot stays empty here,
    and a slot that already carries bold is not bolded twice.
    """
    value = getattr(current(), role, "")
    if bold and value and not _carries_bold(value):
        return Escape.SGR.format("1") + value
    return value


def _carries_bold(value: str) -> bool:
    """Whether any SGR sequence in ``value`` already turns bold on."""
    for seq in value.split(Escape.CSI)[1:]:
        if not seq.endswith("m"):
            continue
        params = seq[:-1].split(";")
        index = 0
        while index < len(params):
            param = params[index]
            # 38/48/58 introduce an extended colour; their arguments (5;n or
            # 2;r;g;b) include bare 1s that are colours, not the bold flag.
            if param in ("38", "48", "58") and index + 1 < len(params):
                if params[index + 1] == "5":
                    index += 3
                    continue
                if params[index + 1] == "2":
                    index += 5
                    continue
            if param == "1":
                return True
            index += 1
    return False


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


_ANSI16_RGB = (
    (0, 0, 0),
    (128, 0, 0),
    (0, 128, 0),
    (128, 128, 0),
    (0, 0, 128),
    (128, 0, 128),
    (0, 128, 128),
    (192, 192, 192),
    (128, 128, 128),
    (255, 0, 0),
    (0, 255, 0),
    (255, 255, 0),
    (0, 0, 255),
    (255, 0, 255),
    (0, 255, 255),
    (255, 255, 255),
)
_XTERM_LEVELS = (0, 95, 135, 175, 215, 255)
_SGR_RE = re.compile(rf"{Escape.ESC}\[([0-9;]*)m")


_DEPTH_TERMS = ("kitty", "wezterm", "ghostty", "alacritty", "foot", "contour", "rio", "vte")
_DEPTH_PROGRAMS = ("iterm", "wezterm", "ghostty", "vscode", "apple_terminal", "hyper", "rio")


def _env_colour_depth() -> int:
    """Colour depth from the environment, for the first import before ansi is ready."""
    term = os.environ.get("TERM", "").strip().lower()
    colorterm = os.environ.get("COLORTERM", "").strip().lower()
    program = os.environ.get("TERM_PROGRAM", "").strip().lower()
    if colorterm in ("truecolor", "24bit") or "direct" in term:
        return 1 << 24
    if (
        "256" in term
        or "256" in colorterm
        or any(marker in term for marker in _DEPTH_TERMS)
        or any(marker in program for marker in _DEPTH_PROGRAMS)
    ):
        return 256
    return 16


def _colour_depth() -> int:
    """The terminal colour depth advertised by the environment (16/256/24-bit)."""
    from ctx.term import ansi

    colors = getattr(ansi, "colors", None)
    # During the first import ansi may still be waiting on theme; use the same
    # environment rules directly then, and its detection thereafter.
    return colors() if callable(colors) else _env_colour_depth()


def _index_rgb(index: int) -> tuple[int, int, int]:
    if index < 16:
        return _ANSI16_RGB[index]
    if index < 232:
        n = index - 16
        return (_XTERM_LEVELS[n // 36], _XTERM_LEVELS[(n // 6) % 6], _XTERM_LEVELS[n % 6])
    grey = 8 + 10 * (index - 232)
    return grey, grey, grey


def _ansi16_sgr(rgb: tuple[int, int, int], *, background: bool = False) -> int:
    index = min(
        range(16),
        key=lambda i: sum((a - b) ** 2 for a, b in zip(_ANSI16_RGB[i], rgb, strict=True)),
    )
    base = 40 if background else 30
    return base + index if index < 8 else base + 60 + index - 8


def _downgrade_style(value: str, depth: int) -> str:
    """Rewrite extended SGR colours in ``value`` for a ``depth``-colour terminal."""
    if not value or f"{Escape.ESC}[" not in value or depth >= 256:
        return value

    def convert(match: re.Match[str]) -> str:
        body = match.group(1)
        if not body:
            return match.group(0)
        tokens = body.split(";")
        out: list[str] = []
        i = 0
        while i < len(tokens):
            token = tokens[i]
            if token in ("38", "48") and i + 1 < len(tokens):
                background = token == "48"
                mode = tokens[i + 1]
                if mode == "5" and i + 2 < len(tokens) and tokens[i + 2].isdigit():
                    rgb = _index_rgb(int(tokens[i + 2]))
                    out.append(str(_ansi16_sgr(rgb, background=background)))
                    i += 3
                    continue
                if (
                    mode == "2"
                    and i + 4 < len(tokens)
                    and all(part.isdigit() for part in tokens[i + 2 : i + 5])
                ):
                    rgb = (int(tokens[i + 2]), int(tokens[i + 3]), int(tokens[i + 4]))
                    out.append(str(_ansi16_sgr(rgb, background=background)))
                    i += 5
                    continue
            out.append(token)
            i += 1
        return Escape.SGR.format(";".join(out))

    return _SGR_RE.sub(convert, value)


def _adapt_theme(theme: Theme, depth: int) -> Theme:
    """``theme`` with every extended SGR colour fitted to ``depth``."""
    if depth >= 256:
        return theme

    def fit(value: str) -> str:
        return _downgrade_style(value, depth)

    styles = {name: fit(getattr(theme, name)) for name in _STYLE_FIELDS}
    syntax = replace(
        theme.syntax, **{f.name: fit(getattr(theme.syntax, f.name)) for f in fields(theme.syntax)}
    )
    swarm = replace(
        replace(
            theme.swarm,
            **{
                f.name: fit(getattr(theme.swarm, f.name))
                for f in fields(theme.swarm)
                if f.name != "people"
            },
        ),
        people=tuple(fit(person) for person in theme.swarm.people),
    )
    if (
        all(getattr(theme, name) == value for name, value in styles.items())
        and syntax == theme.syntax
        and swarm == theme.swarm
    ):
        return theme
    return replace(theme, **styles, syntax=syntax, swarm=swarm)


def _fit_environment(theme: Theme) -> Theme:
    if not color_enabled():
        return _plain(theme)
    return _adapt_theme(theme, _colour_depth())


def apply_theme(theme: Theme | None = None) -> Theme:
    global _active
    _active = _fit_environment(theme or resolve_theme())
    # Every block's rows carry the styles of the theme they were built with, so
    # switching palettes has to invalidate all of them, not just repaint.
    cache.bump_generation()
    return _active


# A host that never calls apply_theme() still gets the environment's colour
# policy -- plain under NO_COLOR/TERM=dumb, and the terminal's colour depth --
# for the default palette it paints from.
_active = _fit_environment(_active)
