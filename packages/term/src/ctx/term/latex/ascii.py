"""ASCII downgrade and KaTeX-style ANSI styling for terminal math.

Unicode terminals get KaTeX-inspired styling (italic Greek, bold operators/
relations/arrows) while limited terminals fall back to plain ASCII.
"""

from __future__ import annotations

import os
import re
import unicodedata
from functools import lru_cache

from ctx.term.escapes import Escape

from .symbols import (
    _ASCII_REPL,
    _SUB_BASE,
    _SUB_RUN_RE,
    _SUPER_BASE,
    _SUPER_RUN_RE,
    ANSI_RESET,
    ARROW_CHARS,
    GREEK_CHARS,
    OPERATOR_CHARS,
    RELATION_CHARS,
    SYMBOL_STYLE,
)

# Chars _ASCII_REPL does not cover: display-grid delimiter pieces
# (display.py bracket shapes) and box-drawing rails (boxes.py _RULE, vmatrix).
_LOCAL_ASCII = {
    # stretchy delimiter pieces -> side-appropriate ASCII bracket
    "⎛": "(",
    "⎜": "|",
    "⎝": "(",
    "⎞": ")",
    "⎟": "|",
    "⎠": ")",
    "⎡": "[",
    "⎢": "|",
    "⎣": "[",
    "⎤": "]",
    "⎥": "|",
    "⎦": "]",
    "⎧": "{",
    "⎨": "|",
    "⎩": "{",
    "⎫": "}",
    "⎬": "|",
    "⎭": "}",
    "⎲": "-",
    "⎳": "-",  # summation top/bottom bars
    "⎴": "[",
    "⎵": "]",
    "⎶": "[]",
    "⎷": "v",  # square brackets, radical hook
    "⎮": "|",
    "⎯": "-",
    # box-drawing horizontals/verticals and junctions
    "─": "-",
    "━": "-",
    "│": "|",
    "┃": "|",
    "║": "||",
    "═": "=",
    "╎": "|",
    "╏": "|",
    "╴": "-",
    "╵": "|",
    "╶": "-",
    "╷": "|",
    "╸": "-",
    "╹": "|",
    "╺": "-",
    "╻": "|",
    "╼": "-",
    "╽": "|",
    "╾": "-",
    "╿": "|",
    "┌": "(",
    "┐": ")",
    "└": "(",
    "┘": ")",
    "├": "|",
    "┤": "|",
    "┬": "-",
    "┴": "-",
    "┼": "+",
    "╞": "|=",
    "╡": "=|",
    "╤": "=",
    "╧": "=",
    # misc math glyphs the symbol tables can emit but _ASCII_REPL lacks
    "ο": "o",
    "Ο": "O",
    "↽": "<-",
    "∢": "angle",
    "≇": "!~=",
    "≨": "<",
    "≩": ">",
    "≼": "<=",
    "≽": ">=",
    "≾": "<~",
    "≿": ">~",
    "⊟": "box-",
    "⋠": "!=",
    "⋡": "!=",
    "⪇": "!=",
    "⪈": "!=",
    "⫋": "subset!=",
    "⫌": "supset!=",
}
#: Typography, not maths: a dumb terminal should show a dash and a quote, not
#: the ``?`` an unmapped punctuation mark fell through to.
_PUNCT_ASCII = {
    "\u2010": "-",
    "\u2011": "-",
    "\u2012": "-",
    "\u2013": "-",
    "\u2014": "-",
    "\u2015": "-",
    "\u2018": "'",
    "\u2019": "'",
    "\u201a": "'",
    "\u201b": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u201e": '"',
    "\u00a0": " ",
    "\u2007": " ",
    "\u2009": " ",
    "\u200a": " ",
    "\u202f": " ",
    "\u200b": "",
    "\u200c": "",
    "\u200d": "",
    "\u2026": "...",
}

# Dedupe: _ASCII_REPL wins on conflicts.
_ASCII = {**_PUNCT_ASCII, **_LOCAL_ASCII, **{k: v for k, v in _ASCII_REPL.items() if len(k) == 1}}
_ASCII_TABLE = {ord(k): v for k, v in _ASCII.items()}


def _unicode_enabled(unicode: bool | None) -> bool:
    if unicode is not None:
        return unicode
    env = os.environ.get("VX_LATEX_UNICODE")
    if env is not None:
        return env.lower() not in {"0", "false", "no", "ascii"}
    if os.environ.get("NO_UNICODE") or os.environ.get("ASCII_ONLY"):
        return False
    term = os.environ.get("TERM", "")
    return term != "dumb"


# Reverse maps are built lazily inside _ascii_fallback from SUPERSCRIPT/SUBSCRIPT.

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

# KaTeX-style roles from symbols.py: Greek italic, operators/relations/arrows bold.
_STYLED_CHARS = GREEK_CHARS | OPERATOR_CHARS | RELATION_CHARS | ARROW_CHARS


def _script_ascii(run: str, base: dict, mark: str) -> str:
    s = "".join(base[c] for c in run)
    return mark + s if len(s) == 1 else f"{mark}({s})"


#: Combining marks NFKD leaves behind, deleted in C rather than by a per-word
#: Python loop over four ranges.
_COMBINING_DELETE = {
    cp: None
    for lo, hi in ((0x0300, 0x036F), (0x20D0, 0x20FF), (0xFE20, 0xFE2F), (0x1AB0, 0x1AFF))
    for cp in range(lo, hi + 1)
}

#: Runs of non-ASCII text. Everything between two runs is ASCII and is copied
#: through untouched, so a mostly-ASCII part pays only for its few symbols --
#: a 50 KB reply holds a few dozen, and looking at each of its characters was
#: most of a cold render's cost on a dumb terminal.
_NON_ASCII_RUN_RE = re.compile(r"[^\x00-\x7f]+")

_MATHEMATICAL_DIGITS = {
    "ZERO": "0",
    "ONE": "1",
    "TWO": "2",
    "THREE": "3",
    "FOUR": "4",
    "FIVE": "5",
    "SIX": "6",
    "SEVEN": "7",
    "EIGHT": "8",
    "NINE": "9",
}


@lru_cache(maxsize=4096)
def _map_char(ch: str) -> str:
    """One non-ASCII character's ASCII stand-in, as the per-part walk decided it."""
    mapped = _ASCII.get(ch)
    if mapped is not None:
        return mapped
    name = unicodedata.name(ch, "")
    if "MATHEMATICAL" in name:
        tail = name.split()[-1]
        if len(tail) == 1 and tail.isalnum():
            return tail
        if tail in _MATHEMATICAL_DIGITS:
            return _MATHEMATICAL_DIGITS[tail]
    decomp = unicodedata.normalize("NFKD", ch)
    decomp = "".join(c for c in decomp if not 0x0300 <= ord(c) <= 0x036F)
    if decomp and decomp.isascii():
        return decomp
    if unicodedata.category(ch).startswith("L"):
        # Prose, not maths: keep the letter, do not shred the sentence.
        return ch
    return "?"


@lru_cache(maxsize=4096)
def _ascii_run(run: str) -> str:
    """Downgrade one run of non-ASCII text; the same symbols recur everywhere."""
    # Group script runs so x^{n+1} -> x^(n+1), not x^n^+^1. A script run cannot
    # straddle an ASCII character, so a run boundary never splits one.
    if _SUPER_RUN_RE.search(run):
        run = _SUPER_RUN_RE.sub(lambda m: _script_ascii(m.group(0), _SUPER_BASE, "^"), run)
    if _SUB_RUN_RE.search(run):
        run = _SUB_RUN_RE.sub(lambda m: _script_ascii(m.group(0), _SUB_BASE, "_"), run)
    # Map known symbols before NFKD so decomposable negations (∉, ≮, ...) survive.
    run = unicodedata.normalize("NFKD", run.translate(_ASCII_TABLE))
    run = run.translate(_COMBINING_DELETE)
    if run.isascii():
        return run
    return "".join(ch if ord(ch) < 128 else _map_char(ch) for ch in run)


@lru_cache(maxsize=256)
def _ascii_fallback(text: str) -> str:
    """Downgrade Unicode *math* output to ASCII for limited terminals.

    Only maths is degraded. This runs over a whole message part, so mapping
    every unknown character to ``?`` turned ordinary prose into noise on a
    dumb terminal ("Café, 日本語" became "Cafe, ???"); letters that have no
    ASCII form are now left as they are, and the fast path returns an ASCII
    part untouched instead of running three passes over it.

    Parts repeat -- a resize repaints the same transcript, streaming re-renders
    each paragraph as it settles -- so a part and each of its non-ASCII runs are
    memoised on their text, which is all the result depends on.
    """
    if text.isascii():
        return text
    # Strip ANSI styling injected by other renderers; fallback must be plain.
    if Escape.ESC in text:
        text = _ANSI_RE.sub("", text)
    out: list[str] = []
    pos = 0
    for match in _NON_ASCII_RUN_RE.finditer(text):
        out.append(text[pos : match.start()])
        out.append(_ascii_run(match.group(0)))
        pos = match.end()
    out.append(text[pos:])
    return "".join(out)


def _style_math(text: str) -> str:
    """Apply KaTeX-inspired ANSI styling to Unicode math output.

    Greek letters get italic; operators/relations/arrows get bold. Existing
    ANSI sequences are preserved. Plain ASCII and already-styled spans pass
    through.
    """
    if Escape.ESC in text:
        parts = _ANSI_RE.split(text)
        escapes = _ANSI_RE.findall(text)
        styled = [_style_segment(p) for p in parts]
        out: list[str] = []
        for i, seg in enumerate(styled):
            out.append(seg)
            if i < len(escapes):
                out.append(escapes[i])
        return "".join(out)
    return _style_segment(text)


def _style_segment(text: str) -> str:
    if not text:
        return text
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        style = SYMBOL_STYLE.get(ch)
        if style is not None and ch in _STYLED_CHARS:
            j = i
            while j < n and SYMBOL_STYLE.get(text[j]) == style and text[j] in _STYLED_CHARS:
                j += 1
            out.append(f"{style}{text[i:j]}{ANSI_RESET}")
            i = j
        else:
            out.append(ch)
            i += 1
    return "".join(out)
