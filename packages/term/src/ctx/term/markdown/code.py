"""Code panels and the quiet vx-style syntax highlight."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from ctx.term import ansi
from ctx.term import theme as _theme


def code_panel(body: list[str], language: str, cols: int) -> list[str]:
    """vx's transcript code panel: ``─ zig ─`` over the code and a rule below.

    Mirrors ``renderCodeBlockForTranscript`` in
    src/ui/render_engine/transcript_blocks.zig: dim rules, no side rails, and
    a panel as wide as the code or its label, whichever is wider.
    """
    code = [line for line in body if not line.startswith("\x00lang:")]
    max_code = max((ansi.width(line) for line in code), default=0)
    label_width = min(ansi.width(language), max(0, cols - 4)) if language else 0
    panel = min(cols, max(6, max_code, label_width + 4))
    if panel <= 0:
        return []
    rows: list[str] = [_panel_header(language, panel)]
    for line in code or [""]:
        for chunk in ansi.hard_wrap_cached(line.expandtabs(4), max(1, cols - 2)) if line else [""]:
            rows.append(_highlight(chunk, _theme.current()))
    rows.append(f"{ansi.dim()}{ansi.repeat('─', panel)}{ansi.RESET}")
    return rows


def _panel_header(language: str, panel: int) -> str:
    language = ansi.strip_ansi(language).replace("\x1b", "")
    label = ansi.clip(language, panel - 4) if language else ""
    if language and not label:
        label = "?"
    if not label:
        return f"{ansi.dim()}{ansi.repeat('─', panel)}{ansi.RESET}"
    fill = max(0, panel - 3 - ansi.width(label))
    return f"{ansi.dim()}─ {label} {ansi.repeat('─', fill)}{ansi.RESET}"


def _render_code(body: list[str], cols: int) -> list[str]:
    language = ""
    if body and body[0].startswith("\x00lang:"):
        language = body[0][len("\x00lang:") :]
    return code_panel(body, language, cols)


_KEYWORDS = {
    "def",
    "class",
    "return",
    "if",
    "else",
    "elif",
    "for",
    "while",
    "try",
    "except",
    "finally",
    "with",
    "as",
    "import",
    "from",
    "pass",
    "raise",
    "yield",
    "await",
    "async",
    "lambda",
    "in",
    "is",
    "not",
    "and",
    "or",
    "None",
    "True",
    "False",
    "fn",
    "const",
    "var",
    "let",
    "pub",
    "struct",
    "enum",
    "impl",
    "match",
    "use",
    "mod",
    "func",
    "package",
    "type",
    "interface",
    "go",
    "defer",
    "range",
    "switch",
    "case",
    "break",
    "continue",
    "local",
    "then",
    "do",
    "done",
    "fi",
    "esac",
}
_COMMENT_PREFIXES = ("#", "//", "/*", "*", "--", ";;")


def highlight_line(line: str, theme: Any | None = None) -> str:
    """One code line, painted. A search hit reads like a line out of a file."""
    return _highlight(line, theme if theme is not None else _theme.current())


def _highlight(line: str, theme) -> str:
    """A quiet vx-style highlight: comments dim, strings and numbers lighter."""
    return _highlight_cached(line, theme)


@lru_cache(maxsize=16384)
def _highlight_cached(line: str, theme) -> str:
    return _highlight_impl(line, theme)


def _highlight_impl(line: str, theme) -> str:
    line = ansi.strip_ansi(line).replace("\x1b", "")
    stripped = line.lstrip()
    indent = line[: len(line) - len(stripped)]
    if stripped.startswith(_COMMENT_PREFIXES):
        return f"{indent}{theme.syntax.comment_style}{stripped}{ansi.RESET}"
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch in "\"'`":
            j = i + 1
            while j < n and line[j] != ch:
                j += 2 if line[j] == "\\" else 1
            j = min(j + 1, n)
            out.append(f"{theme.syntax.string_style}{line[i:j]}{ansi.RESET}")
            i = j
            continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (line[j].isalnum() or line[j] == "_"):
                j += 1
            word = line[i:j]
            if word in _KEYWORDS:
                out.append(f"{theme.syntax.keyword_style}{word}{ansi.RESET}")
            else:
                out.append(word)
            i = j
            continue
        if ch.isdigit():
            j = i
            while j < n and (line[j].isdigit() or line[j] in "._"):
                j += 1
            out.append(f"{theme.syntax.number_style}{line[i:j]}{ansi.RESET}")
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)
