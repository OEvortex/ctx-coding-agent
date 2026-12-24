"""Small formatting helpers for ctx.term, independent of any application.

Every function here is pure: no I/O, no colour escapes, no reads of the
environment (``shorten_path`` takes its home directory as an argument, and
defaults it to the running user's). Words are measured in terminal cells with
:mod:`ctx.term.ansi`, so a helper that shortens a CJK string shortens the
string a terminal would actually draw.
"""

from __future__ import annotations

import math
import os
import re

from ctx.term import ansi

_CODE_SPAN_RE = re.compile(r"(`+)(?!`)(.*?)(?<!`)\1(?!`)", re.S)
_EMPHASIS_RE = re.compile(r"[*_]+")

#: 1024-based sizes, largest first, with ``format_tokens``' unit letters.
_SIZE_UNITS: tuple[tuple[int, str], ...] = (
    (1 << 40, "TB"),
    (1 << 30, "GB"),
    (1 << 20, "MB"),
    (1 << 10, "KB"),
)

#: ``relative_time`` steps: a span of seconds, its size in the unit below it.
_RELATIVE_STEPS: tuple[tuple[float, float, str], ...] = (
    (60, 1, "s"),
    (3600, 60, "m"),
    (86400, 3600, "h"),
    (604800, 86400, "d"),
)

_VOWELS = frozenset("aeiou")


def format_tokens(n: int) -> str:
    """Compact token count on 1024-based units: ``940``, ``33.8k``, ``1.2M``."""
    for cutoff, unit in ((1 << 40, "T"), (1 << 30, "B"), (1 << 20, "M"), (1 << 10, "k")):
        if n >= cutoff:
            return f"{n / cutoff:.1f}".replace(".0", "") + unit
    return str(n)


def plain_line(text: str) -> str:
    """Flatten one line of markdown down to the words it shows."""
    if "*" not in text and "_" not in text and "`" not in text:
        return text
    parts: list[str] = []
    pos = 0
    for match in _CODE_SPAN_RE.finditer(text):
        parts.append(_EMPHASIS_RE.sub("", text[pos : match.start()]))
        parts.append(match.group(2))
        pos = match.end()
    parts.append(_EMPHASIS_RE.sub("", text[pos:]))
    return "".join(parts)


def duration(seconds: float) -> str:
    """A span in the fewest characters that still read as time.

    ``0.4s``, ``9.9s``, ``12s``, ``1m 23s``, ``2h 05m``, ``3d 4h``. Under ten
    seconds keeps one decimal; everything else is whole units. Seconds are
    not zero-padded (``1m 5s``), while minutes inside an hour are
    (``2h 05m``), the shape a clock shows. Negative input reads as ``0s``.
    Years split into days: ``400d 0h``.
    """
    if not seconds > 0:
        return "0s"
    if seconds < 9.95:
        return f"{seconds:.1f}s"
    total = round(seconds)
    if total < 60:
        return f"{total}s"
    minutes, rest = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m {rest}s"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {minutes:02d}m"
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h"


def bytes(n: int, *, suffix: str = "B") -> str:
    """A size on 1024-based units with one decimal that ``.0`` drops.

    ``0 B``, ``940 B``, ``1 KB``, ``1.5 KB``, ``12 KB``, ``2.4 MB``. Same
    ladder as :func:`format_tokens` (which spells its units ``k``/``M`` for
    tokens); a size spells them ``KB``/``MB`` because that is what a user
    compares against a file manager. Negative sizes keep their sign.
    """
    sign = "-" if n < 0 else ""
    size = abs(int(n))
    for cutoff, unit in _SIZE_UNITS:
        if size >= cutoff:
            return f"{sign}{size / cutoff:.1f}".replace(".0", "") + f" {unit}"
    return f"{sign}{size} {suffix}"


def percent(fraction: float, digits: int = 0) -> str:
    """``fraction`` out of one as a ``%`` reading: ``0.42`` → ``42%``.

    ``digits`` sets the decimals (``percent(0.423, 1) == "42.3%"``). Negative
    fractions clamp to ``0%``; values above one are kept, so an over-budget
    meter can read ``150%``. ``inf`` reads as ``100%`` and ``nan`` as ``0%``.
    """
    if not math.isfinite(fraction):
        return "100%" if fraction > 0 else "0%"
    value = max(0.0, fraction) * 100
    return f"{value:.{max(0, int(digits))}f}%"


def relative_time(then: float, now: float) -> str:
    """How far ``then`` is from ``now``, in one unit: ``5m ago``, ``in 2h``.

    Epoch seconds in, a phrase out. Under a second on either side is
    ``"now"``; a past time ends in ``" ago"`` and a future one starts with
    ``"in "``. Units floor: 119 seconds is ``1m``, not ``2m``.
    """
    delta = now - then
    if not math.isfinite(delta):
        return ""
    if abs(delta) < 1:
        return "now"
    span = abs(delta)
    for limit, size, suffix in _RELATIVE_STEPS:
        if span < limit:
            text = f"{int(span // size)}{suffix}"
            break
    else:
        text = f"{int(span // 604800)}w"
    return f"in {text}" if delta < 0 else f"{text} ago"


def ordinal(n: int) -> str:
    """``n`` with its English suffix: ``1st``, ``2nd``, ``3rd``, ``4th``.

    The suffix follows the last two digits, so ``11th``/``12th``/``13th``
    are right and ``21st``/``101st`` follow them. A negative number keeps
    its sign in front and reads its magnitude.
    """
    value = abs(int(n))
    suffix = "th" if 10 <= value % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
    return f"-{value}{suffix}" if n < 0 else f"{value}{suffix}"


def plural(n: float, word: str, plural_word: str | None = None) -> str:
    """Just the noun, inflected for ``n``: ``1 turn`` / ``3 turns``.

    ``n == 1`` keeps ``word`` as given. Otherwise ``plural_word`` wins when
    supplied; without it the plural is regular (``s``, ``-y`` → ``-ies``,
    ``s``/``x``/``z``/``ch``/``sh`` → ``-es``). Irregulars (``person``,
    ``child``) have to be passed. Use :func:`count` for the number too.
    """
    if n == 1:
        return word
    if plural_word is not None:
        return plural_word
    lowered = word.lower()
    if lowered.endswith(("s", "x", "z", "ch", "sh")):
        return word + "es"
    if lowered.endswith("y") and len(word) > 1 and word[-2].lower() not in _VOWELS:
        return word[:-1] + "ies"
    return word + "s"


def count(n: float, word: str, plural_word: str | None = None) -> str:
    """``n`` and its inflected noun: ``0 lines``, ``1 line``, ``1000 tokens``.

    A whole number drops its ``.0``.
    """
    number = str(int(n)) if float(n).is_integer() else str(n)
    return f"{number} {plural(n, word, plural_word)}"


def shorten_path(path: str, width: int, home: str | None = None) -> str:
    """``path`` in at most ``width`` cells, keeping its most specific end.

    A path under ``home`` (default: the running user's) shows as ``~/…``
    first. When it still does not fit, leading segments are dropped behind a
    single ``…/``; when even one segment does not fit, the tail is kept
    behind ``…``. Never leaves half a wide glyph: a CJK character is either
    whole or absent. ``width <= 0`` yields ``""``.
    """
    if not path:
        return ""
    if width <= 0:
        return ""
    text = path
    root = (home if home is not None else os.path.expanduser("~")).rstrip("/\\")
    if root:
        for sep in ("/", "\\"):
            if text == root or text.startswith(root + sep):
                text = "~" + text[len(root) :]
                break
    if ansi.width(text) <= width:
        return text
    sep = "\\" if "\\" in text and "/" not in text else "/"
    segments = [segment for segment in text.split(sep) if segment]
    if not segments:
        return ansi.clip_ellipsis(text, width)
    if len(segments) > 1:
        kept = [segments[-1]]
        for segment in reversed(segments[:-1]):
            trial = [segment, *kept]
            if ansi.width("…" + sep + sep.join(trial)) <= width:
                kept = trial
            else:
                break
        joined = f"…{sep}{sep.join(kept)}"
        if ansi.width(joined) <= width:
            return joined
    tail = segments[-1]
    if width == 1:
        return "…"
    return "…" + _tail(tail, width - 1)


def truncate_words(text: str, width: int) -> str:
    """``text`` cut between words to ``width`` cells, ending in ``…``.

    Whole words are kept from the front; the ellipsis costs one cell, so the
    kept words fit in ``width - 1``. A first word wider than the row is
    clipped inside itself instead (still ending in ``…``). Text that already
    fits is returned unchanged, and ``width <= 0`` yields ``""``.
    """
    if not text:
        return ""
    if width <= 0:
        return ""
    if ansi.width(text) <= width:
        return text
    if width == 1:
        return "…"
    kept = ""
    for word in text.split():
        trial = f"{kept} {word}" if kept else word
        if ansi.width(trial) + 1 <= width:
            kept = trial
        else:
            break
    if kept:
        return kept + "…"
    return ansi.clip_ellipsis(text.strip(), width)


def _tail(text: str, cells: int) -> str:
    """The last ``cells`` cells of ``text``, never splitting a wide glyph."""
    if cells <= 0:
        return ""
    kept: list[str] = []
    used = 0
    anchored = False
    for char in reversed(text):
        size = ansi.char_width(char)
        if size == 0:
            # A combining mark belongs to the base after it; keep it only when
            # that base itself was kept.
            if anchored:
                kept.append(char)
            continue
        if used + size > cells:
            break
        kept.append(char)
        used += size
        anchored = True
    return "".join(reversed(kept))
