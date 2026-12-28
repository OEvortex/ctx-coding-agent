"""ANSI widths, wrapping and clipping for the vx TUI.

Ported from vx's ``display_width`` / ``assistant_wrap`` / ``row_text``
helpers. Only the pieces the UI needs live here; everything is stdlib.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Mapping
from functools import lru_cache

from ctx.term import theme as _theme
from ctx.term.utility import ANSI_RE, ANY_ESCAPE_RE, OSC_RE, Escape

RESET = Escape.RESET
BOLD = Escape.BOLD
DIM_OFF = Escape.DIM_OFF
ITALIC = Escape.ITALIC
ITALIC_OFF = Escape.ITALIC_OFF
UNDERLINE = Escape.UNDERLINE
UNDERLINE_OFF = Escape.UNDERLINE_OFF


# -- palette accessors -------------------------------------------------------


def _t():
    return _theme.current()


def style(name: str) -> str:
    """The escape slot ``name`` of the active theme."""
    return _theme.style(name)


def dim() -> str:
    return _t().dim_style


def tag() -> str:
    return _t().tag_style


# -- colours ----------------------------------------------------------------


def _rgb(color: str) -> tuple[int, int, int] | None:
    value = str(color).strip().lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    if len(value) != 6:
        return None
    try:
        return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    except ValueError:
        return None


def _xterm256(red: int, green: int, blue: int) -> int:
    """The nearest xterm-256 palette index: the 6x6x6 cube or the grey ramp."""
    levels = (0, 95, 135, 175, 215, 255)

    def level(value: int) -> int:
        return min(range(6), key=lambda i: abs(levels[i] - value))

    r, g, b = level(red), level(green), level(blue)
    cube_error = (levels[r] - red) ** 2 + (levels[g] - green) ** 2 + (levels[b] - blue) ** 2
    grey = min(range(24), key=lambda i: abs(8 + 10 * i - (red + green + blue) / 3))
    grey_value = 8 + 10 * grey
    grey_error = (grey_value - red) ** 2 + (grey_value - green) ** 2 + (grey_value - blue) ** 2
    return 16 + 36 * r + 6 * g + b if cube_error <= grey_error else 232 + grey


def truecolor(env: Mapping[str, str] | None = None) -> bool:
    """Whether the terminal takes 24-bit colour (``COLORTERM`` or a *direct* TERM)."""
    environ = os.environ if env is None else env
    if environ.get("COLORTERM", "").strip().lower() in ("truecolor", "24bit"):
        return True
    return "direct" in environ.get("TERM", "").lower()


#: TERM substrings of emulators whose terminfo advertises 256 colours even when
#: the variable carries no ``256color`` suffix (kitty, WezTerm, ...).
_MODERN_TERMS = ("kitty", "wezterm", "ghostty", "alacritty", "foot", "contour", "rio", "vte")
#: The same for TERM_PROGRAM, which iTerm/VS Code set instead of a modern TERM.
_MODERN_PROGRAMS = ("iterm", "wezterm", "ghostty", "vscode", "apple_terminal", "hyper", "rio")


def colors(env: Mapping[str, str] | None = None) -> int:
    """Colour depth the terminal advertises: 16, 256, or 24-bit (``1 << 24``).

    ``COLORTERM``/``-direct`` TERM mean 24-bit; a ``256color`` TERM or one of
    the modern emulators means the xterm-256 palette; everything else —
    ``xterm``, ``vt100``, ``linux``, ``screen`` — only gets the basic 16.
    """
    environ = os.environ if env is None else env
    if truecolor(environ):
        return 1 << 24
    term = environ.get("TERM", "").strip().lower()
    colorterm = environ.get("COLORTERM", "").strip().lower()
    program = environ.get("TERM_PROGRAM", "").strip().lower()
    if (
        "256" in term
        or "256" in colorterm
        or any(marker in term for marker in _MODERN_TERMS)
        or any(marker in program for marker in _MODERN_PROGRAMS)
    ):
        return 256
    return 16


#: The basic 16-colour ANSI palette, in SGR index order.
_ANSI16 = (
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


def _ansi16(red: int, green: int, blue: int) -> int:
    """The nearest basic-16 palette index (0-7 normal, 8-15 bright)."""
    return min(
        range(16),
        key=lambda i: sum(
            (a - b) ** 2 for a, b in zip(_ANSI16[i], (red, green, blue), strict=True)
        ),
    )


def _sgr16(index: int, *, background: bool = False) -> str:
    base = 40 if background else 30
    code = base + index if index < 8 else base + 60 + index - 8
    return Escape.SGR.format(str(code))


def fg(color: str, *, bold: bool = False) -> str:
    """A foreground SGR from ``#rrggbb`` (or ``rgb``), truecolor when available.

    Falls back to the nearest xterm-256 index, or the nearest of the basic 16
    colours when the terminal only advertises those (``TERM=xterm``/``vt100``/
    ``linux``). Nothing is emitted under ``NO_COLOR``/``TERM=dumb`` (unless
    ``FORCE_COLOR`` says otherwise, matching :func:`ctx.term.theme.color_enabled`).
    An unparseable colour yields ``""`` (or a bare bold) so a caller can
    concatenate the result unconditionally.
    """
    rgb = _rgb(color)
    if rgb is None:
        return BOLD if bold else ""
    if not _theme.color_enabled():
        return BOLD if bold else ""
    mode = "1;" if bold else ""
    depth = colors()
    if depth >= 1 << 24:
        return Escape.SGR.format(f"{mode}38;2;{rgb[0]};{rgb[1]};{rgb[2]}")
    if depth >= 256:
        return Escape.SGR.format(f"{mode}38;5;{_xterm256(*rgb)}")
    index = _ansi16(*rgb)
    code = 30 + index if index < 8 else 90 + index - 8
    return Escape.SGR.format(f"{mode}{code}")


def bg(color: str) -> str:
    """A background SGR from ``#rrggbb`` (or ``rgb``), truecolor when available."""
    rgb = _rgb(color)
    if rgb is None or not _theme.color_enabled():
        return ""
    depth = colors()
    if depth >= 1 << 24:
        return Escape.BG_TRUE.format(*rgb)
    if depth >= 256:
        return Escape.BG_256.format(_xterm256(*rgb))
    return _sgr16(_ansi16(*rgb), background=True)


# -- widths ------------------------------------------------------------------


def strip_ansi(text: str) -> str:
    if Escape.ESC not in text:
        return text
    return _strip_ansi_cached(text)


@lru_cache(maxsize=2048)
def _strip_ansi_cached(text: str) -> str:
    return ANY_ESCAPE_RE.sub("", text)


def sanitize_text(text: str) -> str:
    """Make untrusted text safe to paint, keeping deliberate styling.

    A renderer fed model output or tool stdout must not hand the terminal a
    raw ``ESC``: a clear-screen CSI clears the screen, an OSC title retitles
    it. The rule is:

    * an SGR sequence (``ESC [ … m``) is kept — it only styles text;
    * an OSC 8 hyperlink sequence is kept — it only links text;
    * every other escape sequence is dropped (CSI like ``2J``, other OSC like
      the title, anything unrecognised or truncated);
    * every remaining C0/C1 control character (``U+0000``-``U+001F``,
      ``U+007F``-``U+009F``, i.e. ``unicodedata`` category ``Cc``) is dropped,
      including ``\\r``, except ``\\t`` and ``\\n``; format characters such as
      ZWJ and soft hyphen are not controls and pass through.

    Line breaks survive, so a whole document can go through in one call; use
    :func:`sanitize_line` instead when the result must be exactly one row.
    Text without a control character or ``ESC`` is returned unchanged.
    """
    if Escape.ESC not in text:
        # No escapes to weigh: clean text is returned as it is, and a string
        # with a control character is scrubbed by one table-driven pass.
        return text if text.isprintable() else text.translate(_CONTROL_TABLE)
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        # Everything up to the next escape is copied at C speed: a styled row
        # is mostly text between a handful of sequences, and walking it one
        # character at a time was most of this function's cost.
        end = text.find(Escape.ESC, i)
        if end < 0:
            end = n
        if end > i:
            run = text[i:end]
            out.append(run if run.isprintable() else run.translate(_CONTROL_TABLE))
        i = end
        if i >= n:
            break
        if text.startswith(Escape.OSC, i):
            # Only ``ESC ]`` opens an OSC string; testing the second byte
            # first keeps the common SGR row off the slower of the two
            # regexes.
            m = OSC_RE.match(text, i)
            if m:
                seq = m.group(0)
                body = seq[2:-1] if seq.endswith("\x07") else seq[2:-2]
                if body.startswith("8;;"):
                    out.append(seq)
                i = m.end()
                continue
        else:
            m = ANSI_RE.match(text, i)
            if m:
                seq = m.group(0)
                if seq.endswith("m"):
                    out.append(seq)
                i = m.end()
                continue
        # An escape this painter does not recognise: drop the byte and keep
        # scanning from the character after it.
        i += 1
    return "".join(out)


def sanitize_line(text: str) -> str:
    """``sanitize_text`` for a string that has to be exactly one row.

    Same escaping rules, plus every newline is removed: this is the
    last-resort guard a row painter can apply without first proving its
    input holds no line break.
    """
    if "\n" in text:
        # ``str.replace`` on a clean row is a single scan; a table-driven
        # ``translate`` allocates and costs a lookup per character.
        return sanitize_text(text).replace("\n", "")
    return sanitize_text(text)


#: Every C0/C1 control character mapped to nothing, tab and newline excepted.
_CONTROL_TABLE = str.maketrans(
    "", "", "".join(chr(c) for c in (*range(0x20), *range(0x7F, 0xA0)) if c not in (0x09, 0x0A))
)


#: Cells a tab advances to, the terminal's default tab stop.
TAB_CELLS = 8

#: Code points that take no cell at all: joiners, zero-width spaces, the
#: byte-order mark and the keycap enclosing mark (``1`` + VS16 + U+20E3 is
#: two cells, not three). Counted as one, each one shifts the rest of the
#: row left.
_ZERO_WIDTH = frozenset({0x200B, 0x200C, 0x200D, 0x2060, 0x20E3, 0xFEFF})
#: Format characters (``Cf``) that terminals draw or advance over like a glyph
#: and so are not zero-width: a soft hyphen, the Arabic/Syriac sign letters and
#: Syriac abbreviation mark. Every other ``Cf`` -- directional marks, isolates,
#: word joiner, tag characters, interlinear annotations -- takes no cell.
_VISIBLE_FORMAT = frozenset(
    {
        0x00AD,
        0x0600,
        0x0601,
        0x0602,
        0x0603,
        0x0604,
        0x0605,
        0x06DD,
        0x070F,
        0x0890,
        0x0891,
        0x08E2,
    }
)
#: Variation selectors: 15 asks for text presentation, 16 for emoji (2 cells).
_VS15 = 0xFE0E
_VS16 = 0xFE0F

#: Endings that mean a terminal may draw East-Asian-Ambiguous glyphs in two
#: cells. Every rule, separator and box-drawing character vx prints is one of
#: those, so getting this wrong doubles each of them and tears the frame.
_CJK_LANGUAGES = ("ja", "zh", "ko")
_AMBIGUOUS_ENV = "VX_AMBIGUOUS_WIDTH"


#: The measured answer, when a terminal has been asked directly (see
#: ``Terminal.probe_ambiguous``). None means "not measured".
_ambiguous_override: bool | None = None


def set_ambiguous(wide: bool | None) -> None:
    """Pin the ambiguous-width policy; ``None`` goes back to detecting it."""
    global _ambiguous_override, _lane
    _ambiguous_override = wide
    _lane = None
    char_width.cache_clear()
    # Every layer that measured a whole string caches its answer: leaving one
    # warm reported the old measurement for every row already drawn once.
    width.cache_clear()
    _clip_cached.cache_clear()
    _clip_ellipsis_cached.cache_clear()
    _pad_cached.cache_clear()
    _wrap_cached.cache_clear()
    _hard_wrap_cached.cache_clear()
    _clear_dependent_caches()


def _clear_dependent_caches() -> None:
    """Drop cached rows in every term layer that measured cells with the old policy."""
    import sys

    for name, module in list(sys.modules.items()):
        if name == __name__ or not (name == "ctx.term" or name.startswith("ctx.term.")):
            continue
        for value in list(vars(module).values()):
            clear = getattr(value, "cache_clear", None)
            if callable(clear):
                clear()


def ambiguous_pinned() -> bool:
    """Whether the policy is already decided, so no terminal probe is needed."""
    return _ambiguous_override is not None or bool(os.environ.get(_AMBIGUOUS_ENV, "").strip())


def ambiguous() -> bool:
    """Whether this terminal draws ambiguous-width glyphs in two cells.

    A measurement beats ``VX_AMBIGUOUS_WIDTH=wide``/``narrow``, which beats the
    locale: a CJK ``LANG`` is the signal every other terminal tool uses, and its
    absence means narrow, which is what most terminals and nearly every
    phone/desktop emulator does.
    """
    if _ambiguous_override is not None:
        return _ambiguous_override
    override = os.environ.get(_AMBIGUOUS_ENV, "").strip().lower()
    if override in ("wide", "double", "2"):
        return True
    if override in ("narrow", "single", "1"):
        return False
    for name in ("LC_ALL", "LC_CTYPE", "LANG"):
        value = os.environ.get(name, "")
        if not value:
            continue
        # Python's C-locale coercion (and ``uv run``) writes ``LC_CTYPE=C.UTF-8``
        # itself so a missing CJK locale does not crash startup; that is not a
        # user choosing C, so let the remaining variables decide.
        if (
            name == "LC_CTYPE"
            and value.strip().lower() in ("c.utf-8", "c.utf8")
            and os.environ.get("LANG", "")
        ):
            continue
        return value.split(".")[0].split("_")[0].lower() in _CJK_LANGUAGES
    return False


@lru_cache(maxsize=4096)
def char_width(ch: str) -> int:
    """Cells one character takes: 0 (combining, control), 1, or 2 (wide)."""
    code = ord(ch)
    if code != 0x09 and (code < 0x20 or 0x7F <= code <= 0x9F):
        # C0/C1 controls draw nothing. Counting a BEL or CR as a cell made a
        # row measure one cell wider than the terminal paints it, so ``pad``
        # under-filled and every later column drifted. A tab is the exception:
        # width() and friends expand it as a tab stop.
        return 0
    if code < 0xA1:
        # ASCII, and the tab, so plain rows skip the table lookups below. The
        # middle dot and multiplication sign live just above that line and are
        # ambiguous-width, which is why the fast path cannot reach 0x0300.
        return 1
    if code in _ZERO_WIDTH or _VS15 <= code <= _VS16 or 0x1F3FB <= code <= 0x1F3FF:
        # Skin-tone modifiers ride on the previous glyph's cells.
        return 0
    if 0x1160 <= code <= 0x11FF or 0xD7B0 <= code <= 0xD7FF:
        # Hangul medial/final jamo cluster onto the leading jamo, so a
        # decomposed (NFD) syllable is one glyph wide, not three characters.
        return 0
    category = unicodedata.category(ch)
    if category in ("Mn", "Me"):
        # Non-spacing and enclosing marks cluster onto the previous cell
        # wherever they live, including the many whose combining class is 0.
        return 0
    if category == "Cf" and code not in _VISIBLE_FORMAT:
        # Directional marks, isolates, tag characters (subdivision flags) and
        # the rest of the invisible format controls advance no cell.
        return 0
    east_asian = unicodedata.east_asian_width(ch)
    if east_asian in ("W", "F"):
        return 2
    if east_asian == "A" and ambiguous():
        # ``·``, ``─``, ``│``, ``●``, ``→``: narrow by default, two cells in a
        # terminal set to ambiguous=double.
        return 2
    return 1


@lru_cache(maxsize=4096)
def width(text: str) -> int:
    """Visible cells of ``text`` ignoring SGR/OSC sequences.

    Memoized on the row itself, because a frame measures the same rows again
    on the next tick (and the same table cells on every streamed token). The
    cache is cleared with ``char_width`` when the ambiguous-width policy
    changes, so a policy flip cannot leave a stale answer behind.
    """
    if text.isascii() and text.isprintable():
        # The overwhelmingly common row: no escapes and no control character
        # (which is what makes it printable), so one cell per character. Its
        # answer cannot depend on the width policy either.
        return len(text)
    plain = text if Escape.ESC not in text else strip_ansi(text)
    if plain.isascii() and plain.isprintable() and "\t" not in plain:
        return len(plain)
    total = 0
    previous = 1
    joined = False
    for ch in plain:
        if ch == "\t":
            # A tab is not one cell: the terminal jumps to the next stop.
            total += TAB_CELLS - (total % TAB_CELLS)
            previous, joined = 1, False
            continue
        if ch == "\ufe0f":
            # Emoji presentation: the character before it becomes two cells.
            if previous == 1:
                total += 1
            previous, joined = 2, False
            continue
        if ch == "\u200d":
            # A joiner glues the next glyph onto this one: they share its cells.
            previous, joined = 1, True
            continue
        cells = 0 if joined else char_width(ch)
        joined = False
        total += cells
        if cells:
            previous = cells
    return total


def width_upto(text: str, limit: int) -> int:
    """``width(text)`` when it is at most *limit*, else ``limit + 1``.

    A painter clipping an over-wide row only needs to know that it does not
    fit: measuring the whole row first made a 50 000-cell styled row cost
    20 ms per frame. Same accounting as :func:`width` (tabs, VS16, ZWJ),
    stopping as soon as the row is known to overflow.
    """
    if text.isascii() and text.isprintable():
        return len(text) if len(text) <= limit else limit + 1
    plain = text if Escape.ESC not in text else strip_ansi(text)
    if plain.isascii() and plain.isprintable() and "\t" not in plain:
        return len(plain) if len(plain) <= limit else limit + 1
    total = 0
    previous = 1
    joined = False
    for ch in plain:
        if ch == "\t":
            total += TAB_CELLS - (total % TAB_CELLS)
            previous, joined = 1, False
        elif ch == "\ufe0f":
            if previous == 1:
                total += 1
            previous, joined = 2, False
        elif ch == "\u200d":
            previous, joined = 1, True
        else:
            cells = 0 if joined else char_width(ch)
            joined = False
            total += cells
            if cells:
                previous = cells
        if total > limit:
            return limit + 1
    return total


#: ``width`` under its historical private name: the test conftest and
#: ``center`` clear or read the width memo through it, and both names are the
#: same cache.
_width_cached = width


def repeat(ch: str, cells: int) -> str:
    """``ch`` repeated to fill ``cells`` cells, not ``cells`` characters.

    A rule drawn as ``"─" * cols`` is twice the pane in a terminal that draws
    ambiguous glyphs wide; this is the one place that multiplication happens.
    """
    if cells <= 0 or not ch:
        return ""
    each = max(1, char_width(ch))
    count = cells // each
    return ch * count + " " * (cells - count * each)


def clip(text: str, limit: int) -> str:
    """Keep at most ``limit`` cells of styled text, cutting on a unit boundary.

    The cut mirrors :func:`width` cell-for-cell (tabs, ZWJ sequences,
    VS16), and any hyperlink or SGR style still open at the cut is closed,
    so the discarded remainder cannot style whatever follows the clip.
    """
    if limit <= 0:
        return ""
    return _clip_cached(text, limit)


@lru_cache(maxsize=8192)
def _clip_cached(text: str, limit: int) -> str:
    """``clip`` memoized: a streamed table or diff clips the same cells again."""
    if Escape.ESC not in text and "\t" not in text and text.isascii() and text.isprintable():
        return text if len(text) <= limit else text[:limit]
    if width_upto(text, limit) <= limit:
        # A row that already fits -- the common case when painting -- costs one
        # width scan instead of a per-unit walk, and an over-wide one stops
        # scanning the moment it is known to overflow.
        return text
    out: list[str] = []
    used = 0
    previous = 1
    joined = False
    in_link = False
    styled = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == Escape.ESC:
            m = OSC_RE.match(text, i)
            if m:
                seq = m.group(0)
                out.append(seq)
                body = seq[2:-1] if seq.endswith("\x07") else seq[2:-2]
                if body.startswith("8;;"):
                    in_link = bool(body[3:])
                i = m.end()
                continue
            m = ANSI_RE.match(text, i)
            if m:
                seq = m.group(0)
                out.append(seq)
                if seq.endswith("m"):
                    styled = seq != RESET
                i = m.end()
                continue
        if ch == "\t":
            cells = TAB_CELLS - (used % TAB_CELLS)
            next_previous, next_joined = 1, False
        elif ch == "\ufe0f":
            cells = 1 if previous == 1 else 0
            next_previous, next_joined = 2, False
        elif ch == "\u200d":
            cells = 0
            next_previous, next_joined = 1, True
        else:
            cells = 0 if joined else char_width(ch)
            next_previous = cells if cells else previous
            next_joined = False
        if used + cells > limit:
            break
        out.append(ch)
        used += cells
        previous, joined = next_previous, next_joined
        i += 1
    result = "".join(out)
    if in_link:
        result += Escape.HYPERLINK_CLOSE
    if styled:
        result += RESET
    return result


def ellipsis(text: str, limit: int) -> str:
    """vx's trailing ellipsis projection: ``abc…`` inside ``limit`` cells.

    The mark is measured, not assumed: ``…`` is East-Asian-Ambiguous and costs
    two cells in a terminal set to ambiguous=double, where budgeting one cell
    returned ``limit + 1`` cells and every row that clipper painted overflowed.
    A limit too narrow for the mark itself returns ``""`` rather than the mark.
    """
    if limit <= 0:
        return ""
    return _clip_ellipsis_cached(text, limit)


@lru_cache(maxsize=8192)
def _clip_ellipsis_cached(text: str, limit: int) -> str:
    if width_upto(text, limit) <= limit:
        return text
    mark = "…"
    mark_cells = width(mark)
    if limit < mark_cells:
        return ""
    return clip(text, limit - mark_cells) + mark


def trim_start(text: str, limit: int) -> str:
    """The last ``limit`` cells of styled text, a leading ``…`` when it was cut.

    The mirror of :func:`ellipsis`: it keeps the *tail* so a file name or
    a command's end stays visible instead of the path's root. The mark is
    measured, not assumed, and the cut lands on a glyph boundary -- a wide
    glyph is whole or absent, never halved. Styling (and a hyperlink) still
    open where the tail begins is re-opened on it and closed at its end, so the
    result cannot leak a style into whatever follows. Text that already fits is
    returned unchanged; ``limit`` too narrow for the mark yields ``""``.
    """
    if limit <= 0:
        return ""
    if width_upto(text, limit) <= limit:
        return text
    mark = "…"
    mark_cells = width(mark)
    if limit < mark_cells:
        return ""
    return mark + _suffix_cells(text, limit - mark_cells)


def center(text: str, width: int) -> str:
    """``text`` with leading spaces so it sits in the middle of ``width`` cells.

    Trailing cells are left for the caller's row filler, as the sidebar
    dashboard expects: an odd remainder leans left. Text wider than ``width``
    is trimmed at ``width`` rather than overflowing, and a wide glyph is never
    cut in half.
    """
    if width <= 0:
        return ""
    lead = max(0, (width - _width_cached(text)) // 2)
    return clip(" " * lead + text, width)


def _suffix_cells(text: str, cells: int) -> str:
    """The last ``cells`` cells of styled ``text``, on a glyph boundary.

    Mirrors :func:`clip`'s accounting (tabs, ZWJ sequences, VS16), scanning
    forward once so the SGR state at the cut can be replayed onto the tail and
    any still open at the end is closed.
    """
    if cells <= 0:
        return ""
    tokens: list[tuple[str, int]] = []
    total = 0
    previous = 1
    joined = False
    active: list[str] = []
    link_open = ""
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == Escape.ESC:
            m = OSC_RE.match(text, i)
            if m:
                seq = m.group(0)
                tokens.append((seq, 0))
                body = seq[2:-1] if seq.endswith("\x07") else seq[2:-2]
                if body.startswith("8;;"):
                    link_open = seq if body[3:] else ""
                i = m.end()
                continue
            m = ANSI_RE.match(text, i)
            if m:
                seq = m.group(0)
                tokens.append((seq, 0))
                if seq == RESET:
                    active.clear()
                elif seq.endswith("m"):
                    active.append(seq)
                i = m.end()
                continue
            i += 1
            continue
        if ch == "\t":
            cw = TAB_CELLS - (total % TAB_CELLS)
            next_previous, next_joined = 1, False
        elif ch == "\ufe0f":
            cw = 1 if previous == 1 else 0
            next_previous, next_joined = 2, False
        elif ch == "\u200d":
            cw = 0
            next_previous, next_joined = 1, True
        else:
            cw = 0 if joined else char_width(ch)
            next_previous = cw if cw else previous
            next_joined = False
        tokens.append((ch, cw))
        total += cw
        previous, joined = next_previous, next_joined
        i += 1
    target = total - cells
    drop = 0
    cut = len(tokens)
    for index, (_piece, cw) in enumerate(tokens):
        if drop >= target:
            cut = index
            break
        drop += cw
    while cut < len(tokens):
        piece, cw = tokens[cut]
        if cw or piece.startswith(Escape.ESC):
            break
        # The cut landed inside a cluster (a joiner, variation selector or
        # combining mark whose base was dropped); start at the next glyph
        # instead of hanging the mark off the ellipsis.
        cut += 1
    # Replay the style and hyperlink still open where the tail starts.
    replay: list[str] = []
    link_at_cut = ""
    for piece, _cw in tokens[:cut]:
        if piece == RESET:
            replay.clear()
        elif piece.startswith(Escape.HYPERLINK_PREFIX):
            body = piece[2:-1] if piece.endswith("\x07") else piece[2:-2]
            link_at_cut = piece if body[3:] else ""
        elif piece.startswith(Escape.ESC) and piece.endswith("m"):
            replay.append(piece)
    head = (link_at_cut if link_at_cut else "") + "".join(replay)
    body = head + "".join(piece for piece, _cw in tokens[cut:])
    if link_open:
        body += Escape.HYPERLINK_CLOSE
    if active:
        body += RESET
    return body


REVERSE = Escape.REVERSE
REVERSE_OFF = Escape.REVERSE_OFF


def mark_matches(text: str, spans: list[tuple[int, int]]) -> str:
    """Reverse-video plain-text character spans without losing the row's SGR.

    ``27`` turns *only* reverse video off, so a match inside a coloured/spinner
    row keeps its colours on both sides. Spans are (start, end) indices into
    the text with escapes removed; escapes are copied through untouched.
    """
    events: dict[int, list[str]] = {}
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            # Overlapping or touching spans are one match: closing reverse in
            # between would drop the highlight from text still inside a span.
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    for start, end in merged:
        events.setdefault(start, []).append(REVERSE)
        events.setdefault(end, []).append(REVERSE_OFF)
    if not events:
        return text

    out: list[str] = []
    plain_i = 0
    i = 0
    for code in events.get(0, ()):
        out.append(code)
    while i < len(text):
        if text[i] == Escape.ESC:
            match = ANSI_RE.match(text, i) or OSC_RE.match(text, i)
            if match:
                out.append(match.group(0))
                i = match.end()
                continue
        out.append(text[i])
        plain_i += 1
        i += 1
        for code in events.get(plain_i, ()):
            out.append(code)
    return "".join(out)


def osc8(url: str, text: str) -> str:
    """Wrap ``text`` in an OSC 8 hyperlink so terminals can open it directly."""
    safe = "".join(ch for ch in str(url).strip() if ch.isprintable() and ch not in Escape.ST)
    if not safe:
        return text
    return f"{Escape.HYPERLINK_OPEN.format(safe)}{text}{Escape.HYPERLINK_CLOSE}"


def link_at(text: str, col: int) -> str | None:
    """The OSC 8 destination covering display column ``col`` of ``text``."""
    if col < 0:
        return None
    uri: str | None = None
    cell = 0
    previous, joined = 1, False
    i = 0
    while i < len(text):
        if text[i] == Escape.ESC:
            match = OSC_RE.match(text, i)
            if match:
                raw = match.group(0)
                body = raw[2:-1] if raw.endswith("\x07") else raw[2:-2]
                if body.startswith("8;;"):
                    uri = body[3:] or None
                i = match.end()
                continue
            match = ANSI_RE.match(text, i)
            if match:
                i = match.end()
                continue
        ch = text[i]
        if ch == "\t":
            size = TAB_CELLS - (cell % TAB_CELLS)
            next_previous, next_joined = 1, False
        elif ch == "\ufe0f":
            size = 1 if previous == 1 else 0
            next_previous, next_joined = 2, False
        elif ch == "\u200d":
            size = 0
            next_previous, next_joined = 1, True
        else:
            size = 0 if joined else char_width(ch)
            next_previous = size if size else previous
            next_joined = False
        if uri is not None and size and cell <= col < cell + size:
            return uri
        cell += size
        previous, joined = next_previous, next_joined
        i += 1
    return None


def _prefix_plain(text: str, limit: int) -> str:
    out = []
    used = 0
    for ch in text:
        cw = char_width(ch)
        if used + cw > limit:
            break
        out.append(ch)
        used += cw
    return "".join(out)


def _suffix_plain(text: str, limit: int) -> str:
    out: list[str] = []
    used = 0
    for ch in reversed(text):
        cw = char_width(ch)
        if used + cw > limit:
            break
        out.append(ch)
        used += cw
    return "".join(reversed(out))


def pad(text: str, target: int) -> str:
    """Pad a styled row with spaces to ``target`` cells."""
    return _pad_cached(text, target)


@lru_cache(maxsize=8192)
def _pad_cached(text: str, target: int) -> str:
    missing = target - width(text)
    if missing <= 0:
        return text
    return text + " " * missing


def fit(widths: list[int], available: int, *, minimum: int = 3) -> list[int] | None:
    """Shrink *widths* into *available* cells by leveling the widest down.

    The widest column loses cells first (the first such column on a
    tie), so a dominant prose column absorbs nearly all the shrink
    before narrow columns are touched. Every column keeps at least
    ``min(minimum, width)`` cells (an empty column counts as one), and
    no column grows past its natural width. Returns ``None`` when even
    those floors do not fit, so callers can switch layout instead of
    overflowing the row.
    """
    natural = [max(1, w) for w in widths]
    if not natural:
        return []
    floors = [min(minimum, w) for w in natural]
    if available < sum(floors):
        return None
    if sum(natural) <= available:
        return natural
    # Level-by-level widest-first decrement: same result as removing one
    # cell at a time from the widest column, without paying a scan per
    # cell on very wide tables.
    out = list(natural)
    by_level: dict[int, list[int]] = {}
    for index, w in enumerate(out):
        if w > floors[index]:
            by_level.setdefault(w, []).append(index)
    levels = sorted(by_level, reverse=True)
    active: list[int] = []
    remaining = sum(natural) - available
    for position, level in enumerate(levels):
        active.extend(by_level[level])
        active.sort()
        target = levels[position + 1] if position + 1 < len(levels) else minimum
        target = max(target, minimum)
        span = level - target
        if span <= 0:
            continue
        capacity = span * len(active)
        if remaining > capacity:
            for index in active:
                out[index] -= span
            remaining -= capacity
            continue
        rounds, rest = divmod(remaining, len(active))
        for index in active:
            out[index] -= rounds
        for index in active[:rest]:
            out[index] -= 1
        break
    return out


# -- wrapping ----------------------------------------------------------------


def wrap(text: str, limit: int) -> list[str]:
    """Word-wrap styled text, keeping SGR state across continuation rows.

    vx reflows prose at word breaks and never breaks a word that fits; a word
    longer than the row is hard-split on display-unit boundaries.
    """
    if limit <= 0:
        return [text]
    rows: list[str] = []
    for paragraph in text.split("\n"):
        if not width(paragraph):
            rows.append("")
            continue
        rows.extend(_wrap_paragraph(paragraph, limit)[0])
    return rows


def _wrap_plain_ascii(
    paragraph: str, limit: int, rows: list[str] | None = None, state: tuple | None = None
) -> tuple[list[str], tuple | None]:
    """One row per word boundary, for prose where one byte is one cell.

    The general path walks the paragraph a character at a time to track
    escapes, tabs and wide glyphs; a streamed prose paragraph has none of
    them, and word lengths give the same answer without the walk.

    *state* is where an earlier run stopped (see :func:`_wrap_state`): the
    words before it are already in *rows*, and the run picks up at the word
    it stopped in front of, which is the only one a grown text can change.
    """
    words = paragraph.split()
    if state is None:
        rows = []
        index, cur, cur_w = 0, "", 0
    else:
        _, index, cur, cur_w, laid = state
        if rows is None:
            rows = []
        del rows[laid:]
    snap: tuple | None = None
    while index < len(words):
        snap = ("plain", index, cur, cur_w, len(rows))
        word = words[index]
        index += 1
        size = len(word)
        if cur_w:
            if cur_w + 1 + size <= limit:
                cur = f"{cur} {word}"
                cur_w += 1 + size
                continue
            rows.append(cur)
            cur, cur_w = "", 0
        if size > limit:
            while size > limit:
                rows.append(word[:limit])
                word = word[limit:]
                size -= limit
        cur, cur_w = word, size
    rows.append(cur)
    return rows, snap


def _wrap_paragraph(
    paragraph: str, limit: int, rows: list[str] | None = None, state: tuple | None = None
) -> tuple[list[str], tuple | None]:
    """``wrap`` of one paragraph, with the state a grown paragraph resumes from."""
    plain = paragraph.isascii() and paragraph.isprintable() and "\t" not in paragraph
    if state is not None and (state[0] == "plain") != plain:
        # The text grew into (or out of) the plain path, whose loop keeps a
        # different state: lay it out again rather than guess.
        state = None
        rows = None
    if plain:
        return _wrap_plain_ascii(paragraph, limit, rows, state)
    return _wrap_rich(paragraph, limit, rows, state)


def _wrap_rich(
    paragraph: str, limit: int, rows: list[str] | None = None, state: tuple | None = None
) -> tuple[list[str], tuple | None]:
    """The escape-, tab- and wide-glyph-aware wrap, resumable like the plain one."""
    if state is None:
        rows = []
        cur: list[str] = []
        cur_w = 0
        word: list[str] = []
        word_w = 0
        word_style: list[str] = []
        active: list[str] = []
        i = 0
        previous, joined = 1, False
    else:
        _, i, cur, cur_w, word, word_w, word_style, active, laid, previous, joined = state
        cur, word, active, word_style = list(cur), list(word), list(active), list(word_style)
        if rows is None:
            rows = []
        del rows[laid:]
    snap: tuple | None = None
    snap_rows = len(rows) - 1

    def flush(at: int) -> None:
        nonlocal cur, cur_w, word, word_w, snap, snap_rows
        if not word:
            return
        # Recorded before the word is placed: resuming from here replays this
        # exact flush, which is a word boundary or the end of the text, so the
        # rows in front of it cannot move when more text arrives. Once per row
        # is enough -- the state is copied, and a word no row starts on would
        # only make the resume cheaper to do and costlier to record.
        if len(rows) != snap_rows:
            snap = (
                "rich",
                at,
                tuple(cur),
                cur_w,
                tuple(word),
                word_w,
                tuple(word_style),
                tuple(active),
                len(rows),
                previous,
                joined,
            )
            snap_rows = len(rows)
        if cur_w and cur_w + 1 + word_w > limit:
            rows.append("".join(cur))
            cur = list(word_style)
            cur_w = 0
        if cur_w + word_w > limit:
            # A single unbreakable word wider than the row, whether or not
            # the row already held something. The word may hold escape
            # sequences, which have no width and must not be measured as
            # characters, and runs of plain text, which are split back into
            # cells here because this is where the row actually breaks.
            word_previous, word_joined = 1, False
            # The style in effect at each split comes from the escapes the
            # word itself carries, not ``active``: by the time a paragraph's
            # last word is flushed, a trailing reset has already cleared it.
            row_style = list(word_style)
            for piece in word:
                if piece.startswith(Escape.ESC):
                    cur.append(piece)
                    if piece == RESET:
                        row_style.clear()
                    elif piece.endswith("m"):
                        row_style.append(piece)
                    continue
                for unit in piece:
                    if unit == "\ufe0f":
                        cw = 1 if word_previous == 1 else 0
                        next_previous, next_joined = 2, False
                    elif unit == "\u200d":
                        cw = 0
                        next_previous, next_joined = 1, True
                    else:
                        cw = 0 if word_joined else char_width(unit)
                        next_previous = cw if cw else word_previous
                        next_joined = False
                    if cw and cur_w and cur_w + cw > limit:
                        # Break only a row that holds a cell. A glyph wider
                        # than the whole row has to ride it out, because
                        # breaking first would emit an empty row in front of
                        # it -- a blank line no caller can explain.
                        rows.append("".join(cur))
                        cur = list(row_style)
                        cur_w = 0
                    cur.append(unit)
                    cur_w += cw
                    word_previous, word_joined = next_previous, next_joined
            word.clear()
            word_w = 0
            return
        if cur_w:
            cur.append(" ")
            cur_w += 1
        cur.extend(word)
        cur_w += word_w
        word.clear()
        word_w = 0

    n = len(paragraph)
    while i < n:
        ch = paragraph[i]
        if ch == Escape.ESC:
            m = ANSI_RE.match(paragraph, i) or OSC_RE.match(paragraph, i)
            if m:
                seq = m.group(0)
                if not word:
                    word_style = list(active)
                word.append(seq)
                if seq == RESET:
                    active.clear()
                elif seq.endswith("m"):
                    active.append(seq)
                i = m.end()
                continue
        if ch == " ":
            flush(i)
            previous, joined = 1, False
            i += 1
            continue
        if " " < ch < "\x7f":
            # A run of plain printable ASCII: every character is one cell and
            # none of them is an escape, so the row only has to be checked
            # once for room instead of once per character.
            end = i + 1
            while end < n:
                following = paragraph[end]
                if following <= " " or following >= "\x7f":
                    break
                end += 1
            if word_w == 0 and cur_w and cur_w + 1 > limit:
                flush(i)
            if not word:
                word_style = list(active)
            word.append(paragraph[i:end])
            word_w += end - i
            previous, joined = 1, False
            i = end
            continue
        if ch == "\t":
            cw = TAB_CELLS - ((cur_w + word_w) % TAB_CELLS)
            next_previous, next_joined = 1, False
        elif ch == "\ufe0f":
            cw = 1 if previous == 1 else 0
            next_previous, next_joined = 2, False
        elif ch == "\u200d":
            cw = 0
            next_previous, next_joined = 1, True
        else:
            cw = 0 if joined else char_width(ch)
            next_previous = cw if cw else previous
            next_joined = False
        if cw and cur_w + word_w + cw > limit and word_w == 0 and cur_w:
            # No room left on this row for the first unit of a word.
            flush(i)
        if not word:
            word_style = list(active)
        word.append(ch)
        word_w += cw
        previous, joined = next_previous, next_joined
        i += 1
    flush(n)
    rows.append("".join(cur))
    return rows, snap


def _wrap_state(text: str, limit: int) -> tuple[tuple[str, ...], tuple | None]:
    """``wrap`` of *text*, and where a grown version of it can resume from.

    No state comes back for text that is not one paragraph, or that is empty:
    a caller growing such a text lays it out in full, which is what it costs
    today anyway.
    """
    if limit <= 0:
        return (text,), None
    if "\n" in text:
        return tuple(wrap(text, limit)), None
    if not width(text):
        return ("",), None
    rows, state = _wrap_paragraph(text, limit)
    if state is not None and _ends_mid_escape(text):
        # The tail is the start of a sequence the wrap could only read in
        # part; the rest of it arrives next frame and changes how the tail is
        # measured, so there is nothing safe to resume from.
        state = None
    return tuple(rows), state


def _ends_mid_escape(text: str) -> bool:
    """Whether *text* ends inside an escape sequence."""
    at = text.rfind(Escape.ESC)
    if at < 0:
        return False
    return ANSI_RE.match(text, at) is None and OSC_RE.match(text, at) is None


def hard_wrap(text: str, limit: int) -> list[str]:
    """Character-wise wrap for literal or styled text (code, paths).

    Escapes are copied without taking a cell and are never split across a row
    boundary; every row after the first re-opens the SGR sequences still in
    effect at that point, so each row means the same style on its own.
    """
    if limit <= 0:
        return [text]
    rows: list[str] = []
    cur: list[str] = []
    cur_w = 0
    active: list[str] = []
    previous = 1
    joined = False

    def flush() -> None:
        nonlocal cur, cur_w
        rows.append("".join(cur))
        cur = list(active)
        cur_w = 0

    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == Escape.ESC:
            m = ANSI_RE.match(text, i) or OSC_RE.match(text, i)
            if m:
                seq = m.group(0)
                cur.append(seq)
                if seq == RESET:
                    active.clear()
                elif seq.endswith("m"):
                    active.append(seq)
                i = m.end()
                continue
        if ch == "\n":
            flush()
            previous, joined = 1, False
            i += 1
            continue
        if ch == "\t":
            cw = TAB_CELLS - (cur_w % TAB_CELLS)
            next_previous, next_joined = 1, False
        elif ch == "\ufe0f":
            cw = 1 if previous == 1 else 0
            next_previous, next_joined = 2, False
        elif ch == "\u200d":
            cw = 0
            next_previous, next_joined = 1, True
        else:
            cw = 0 if joined else char_width(ch)
            next_previous = cw if cw else previous
            next_joined = False
        if cw and cur_w and cur_w + cw > limit:
            # A row with no cell on it cannot be broken: a wide glyph in a
            # one-cell row would otherwise be pushed onto its own row behind
            # an empty one. It overflows by a cell instead and the caller's
            # clip trims it.
            flush()
            previous, joined = 1, False
            if ch == "\t":
                cw = TAB_CELLS
        cur.append(ch)
        cur_w += cw
        previous, joined = next_previous, next_joined
        i += 1
    rows.append("".join(cur))
    return rows


# -- memoized variants ---------------------------------------------------------
#
# Streaming re-renders the same finished lines on every token: a paragraph that
# closed two deltas ago wraps identically again. The caches key on the styled
# text itself, so a theme change produces different keys rather than stale rows.


@lru_cache(maxsize=16384)
def _wrap_cached(text: str, limit: int) -> tuple[tuple[str, ...], tuple | None]:
    """``wrap`` of one text, memoized, with the state a grown text resumes from."""
    return _wrap_state(text, limit)


@lru_cache(maxsize=16384)
def _hard_wrap_cached(text: str, limit: int) -> tuple[str, ...]:
    return tuple(hard_wrap(text, limit))


#: The paragraph a stream is still growing, and where its layout stopped:
#: ``(limit, text laid out, rows, state)``. One lane, because only the last
#: paragraph of a streaming reply changes between frames. It is handed to a
#: text that ``_wrap_cached`` had not seen before -- the one that just arrived
#: -- so the paragraphs already settled in that cache cannot take it over.
_lane: tuple[int, str, tuple[str, ...], tuple | None] | None = None


def _resume(
    text: str, limit: int, rows: tuple[str, ...], state: tuple
) -> tuple[tuple[str, ...], tuple | None] | None:
    """The layout of *text* picked up from *state*, or ``None`` if it cannot be."""
    if state[0] == "plain":
        if not (text.isascii() and text.isprintable() and "\t" not in text):
            return None
        grown, resumed = _wrap_plain_ascii(text, limit, list(rows), state)
        return tuple(grown), resumed
    grown, resumed = _wrap_rich(text, limit, list(rows), state)
    return tuple(grown), resumed


def wrap_cached(text: str, limit: int) -> tuple[str, ...]:
    """``wrap`` memoized; callers treat the result as read-only.

    A paragraph that only *grows* -- the reply being streamed, a few characters
    appended per frame -- is not laid out end to end on every frame. The layout
    of the part that has settled is kept, along with the point in the text it
    settled at, and only the tail past that point is laid out again: word
    wrapping decides a break from the text in front of it, so the rows before
    that point cannot move.

    The result is the one a full wrap gives, which
    ``test_ansi.TestWrap.test_a_grown_paragraph_wraps_like_a_full_one`` pins.
    """
    global _lane
    lane = _lane
    if lane is not None and lane[0] == limit and text.startswith(lane[1]):
        if text == lane[1]:
            return lane[2]
        if lane[3] is not None:
            resumed = _resume(text, limit, lane[2], lane[3])
            if resumed is not None:
                _lane = (limit, text, resumed[0], None if _ends_mid_escape(text) else resumed[1])
                return resumed[0]
    laid = _wrap_cached.cache_info().hits
    rows, state = _wrap_cached(text, limit)
    if state is not None and _wrap_cached.cache_info().hits == laid:
        # Laid out for the first time, so this is the text that just arrived:
        # the lane follows it. A paragraph the cache already knew is settled,
        # and must not take the lane from the one that is still growing.
        _lane = (limit, text, rows, state)
    return rows


def hard_wrap_cached(text: str, limit: int) -> tuple[str, ...]:
    """``hard_wrap`` memoized; callers treat the result as read-only."""
    return _hard_wrap_cached(text, limit)


# -- ctx rich markup ---------------------------------------------------------

_TAG_RE = re.compile(r"\[(/?)(#[0-9A-Fa-f]{6}|[A-Za-z_][A-Za-z0-9_#-]*)\]")

_COLORS = {
    "black": 30,
    "red": 31,
    "green": 32,
    "yellow": 33,
    "blue": 34,
    "magenta": 35,
    "cyan": 36,
    "white": 37,
    "grey": 90,
    "gray": 90,
    "bright_black": 90,
    "bright_red": 91,
    "bright_green": 92,
    "bright_yellow": 93,
    "bright_blue": 94,
    "bright_magenta": 95,
    "bright_cyan": 96,
    "bright_white": 97,
}

_ATTRS = {"bold": 1, "dim": 2, "italic": 3, "underline": 4, "blink": 5, "reverse": 7, "strike": 9}


def _sgr_for_tag(name: str) -> str | None:
    # vx's palette is monochrome: named colors from ctx markup collapse onto
    # the theme's muted slots so tool output keeps vx's look. An explicit hex
    # is the caller saying they want that colour, so it stays.
    if name == "term-code":
        return _t().inline_code_open.strip(Escape.RESET_SHORT)
    if name in _ATTRS:
        return str(_ATTRS[name])
    if name in _COLORS:
        return _t().dim_style.strip(Escape.RESET_SHORT)
    if name.startswith("#"):
        return fg(name).strip(Escape.RESET_SHORT) or None
    return None


def markup(text: str) -> str:
    """Convert ctx rich markup (``[dim]x[/dim]``) into ANSI escapes."""
    if "[" not in text:
        return text
    out: list[str] = []
    active: list[tuple[str, str]] = []
    current = ""
    pos = 0

    def combined() -> list[str]:
        # Whole parameter groups are deduped, never single codes: ``38;2;255;0;0``
        # legitimately repeats a component and dropping it shifts the colour.
        groups: list[list[str]] = []
        for _, sgr in active:
            group = [code for code in sgr.split(";") if code]
            if group and group not in groups:
                groups.append(group)
        return [code for group in groups for code in group]

    for m in _TAG_RE.finditer(text):
        if m.start() > pos:
            out.append(text[pos : m.start()])
        closing = m.group(1) == "/"
        name = m.group(2)
        literal = False
        if closing:
            for i in range(len(active) - 1, -1, -1):
                if active[i][0] == name:
                    del active[i]
                    break
            else:
                literal = True
        else:
            sgr = _sgr_for_tag(name)
            if sgr is None:
                literal = True
            else:
                active.append((name, sgr))
        if literal:
            out.append(m.group(0))
        new = combined()
        old = current.split(";") if current else []
        if new != old:
            if not new:
                out.append(RESET)
            elif set(old) <= set(new):
                out.append(Escape.SGR.format(";".join(new)))
            else:
                # A tag closed while inner ones stayed open. The remaining
                # codes cannot turn the dropped attribute off -- ``1m`` does
                # not stop ``31m`` -- so reset first, then reapply them.
                out.append(RESET + Escape.SGR.format(";".join(new)))
            current = ";".join(new)
        pos = m.end()
    if pos < len(text):
        out.append(text[pos:])
    if current:
        out.append(RESET)
    return "".join(out)
