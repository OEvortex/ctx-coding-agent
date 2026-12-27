"""Theme glue for components.

The ``Icon`` name -> glyph table, and ``Color`` argument -> SGR style
resolution: named slots, ``chart1``..``chartN`` (the swarm palette) and
``#rrggbb`` / ``#rgb`` literals."""

from __future__ import annotations

import re

from ctx.term.utility import Escape

from .values import _str

_ICONS = {
    "check": "✓",
    "check-circle": "✓",
    "x": "✗",
    "x-circle": "✗",
    "plus": "+",
    "minus": "−",
    "arrow-right": "→",
    "arrow-left": "←",
    "arrow-up": "↑",
    "arrow-down": "↓",
    "clock": "◷",
    "calendar": "▦",
    "copy": "⧉",
    "info": "i",
    "alert-triangle": "!",
    "map-pin": "◎",
    "search": "⌕",
    "star": "★",
    "heart": "♥",
    "circle": "○",
    "dot": "•",
    "trash-2": "✕",
    "user": "◉",
    "user-plus": "+",
    "rotate-ccw": "↺",
    "shuffle": "⇄",
    "dices": "⚄",
    "shield-check": "✓",
    "lightbulb": "✦",
    "navigation": "➤",
    "hourglass": "◔",
    "party-popper": "✦",
    "calendar-plus": "+",
    "dollar-sign": "$",
    "percent": "%",
    "settings": "⚙",
    "menu": "☰",
    "chevron-down": "▾",
    "chevron-right": "▸",
    "external-link": "↗",
    "download": "↓",
    "upload": "↑",
    "edit": "✎",
    "file": "▤",
    "image": "▣",
    "video": "▷",
    "music": "♪",
    "home": "⌂",
    "lock": "⚿",
    "eye": "◉",
    "sun": "☀",
    "moon": "☾",
}


def _icon(name: object) -> str:
    return _ICONS.get(_str(name), "•")


def _color_style(color: object, theme) -> str:
    if not isinstance(color, str) or not color:
        return ""
    named = {
        "ink": theme.hint_style,
        "muted": theme.dim_style,
        "faint": theme.dim_style,
        "surface": theme.dim_style,
        "info": theme.link_style,
        "success": theme.green_style,
        "warning": theme.warning_style,
        "danger": theme.red_style,
        "primary": theme.selected_completion_style,
        "neutral": theme.dim_style,
        "purple": theme.swarm.people[3] if len(theme.swarm.people) > 3 else theme.hint_style,
        "pink": theme.swarm.people[4] if len(theme.swarm.people) > 4 else theme.hint_style,
    }
    if color in named:
        return named[color]
    if re.fullmatch(r"chart(\d+)", color):
        index = int(color[5:]) - 1
        people = theme.swarm.people
        return people[index % len(people)] if people else theme.hint_style
    if re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        r, g, b = (int(color[i : i + 2], 16) for i in (1, 3, 5))
        return Escape.FG_TRUE.format(r, g, b)
    if re.fullmatch(r"#[0-9a-fA-F]{3}", color):
        r, g, b = (int(c * 2, 16) for c in color[1:])
        return Escape.FG_TRUE.format(r, g, b)
    return ""
