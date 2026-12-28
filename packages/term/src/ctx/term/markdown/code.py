"""Code panels, the language registry, and the vx syntax highlight.

One highlighter paints a fenced block. By default it paints keywords, strings,
numbers, comments, function names (an identifier before ``(``) and operators
from the theme's :class:`~ctx.term.theme.SyntaxPalette`. A host that wants
more registers a grammar per language (:func:`register_language`) or installs
a highlighter (:func:`set_highlighter`) -- :func:`pygments_highlighter` adapts
Pygments, imported only when it is actually used, so ``ctx-term`` keeps its
stdlib-only promise.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from ctx.term import ansi
from ctx.term import theme as _theme
from ctx.term.utility import Escape

#: A highlighter hook: ``(line, language) -> styled line``, or ``None`` to
#: leave the line to the built-in highlighter.
Highlighter = Callable[[str, str], "str | None"]

#: A fence renderer: ``(body_lines, cols) -> rows | None``. Returning ``None``
#: declines the block, which then falls through to :func:`code_panel`.
FenceRenderer = Callable[[list[str], int], "list[str] | None"]

#: Language name -> renderer; ``mermaid`` ships registered.
_FENCE_RENDERERS: dict[str, FenceRenderer] = {}

#: Which multi-line block a line left open, so the next line knows to continue
#: it. Lines are highlighted one at a time and independently cached, so the
#: state travels in the call rather than in a global: ``_block_state`` returns
#: the state this line *ends* in and the caller passes it to the next line.
_BLOCK_NONE = 0
#: The triple quote being tracked, one value per quote character.
_BLOCK_TRIPLE = {'"""': 1, "'''": 2}
_BLOCK_COMMENT = 3


@dataclass(frozen=True)
class Grammar:
    """One language's lexical shape: enough to colour a line, no parser."""

    #: Reserved words, matched whole. Compared upper-cased when
    #: *case_insensitive*.
    keywords: frozenset[str] = frozenset()
    #: Prefixes that start a line comment; one that opens mid-line dims
    #: the rest of the line.
    line_comments: tuple[str, ...] = ("#", "//")
    #: Quote characters that open a string running to the next same quote.
    quotes: str = "\"'`"
    #: Whether digit runs are painted as numbers.
    numbers: bool = True
    #: Whether keywords match regardless of case (SQL, BASIC, ...).
    case_insensitive: bool = False


def _grammar(
    keywords: str,
    *,
    comments: tuple[str, ...] = ("#", "//"),
    quotes: str = "\"'`",
    numbers: bool = True,
    case_insensitive: bool = False,
) -> Grammar:
    words = frozenset(keywords.split())
    return Grammar(
        keywords=frozenset(word.upper() for word in words) if case_insensitive else words,
        line_comments=comments,
        quotes=quotes,
        numbers=numbers,
        case_insensitive=case_insensitive,
    )


_GRAMMARS: dict[str, Grammar] = {
    "python": _grammar(
        "def class return if else elif for while try except finally with as import "
        "from pass raise yield await async lambda in is not and or None True False "
        "assert del global nonlocal break continue match case"
    ),
    "py": _grammar(
        "def class return if else elif for while try except finally with as import "
        "from pass raise yield await async lambda in is not and or None True False "
        "assert del global nonlocal break continue match case"
    ),
    "zig": _grammar(
        "const var fn pub struct enum union error switch while for if else return "
        "break continue defer try catch async await comptime inline export extern "
        "test usingnamespace orelse and or null undefined unreachable"
    ),
    "rust": _grammar(
        "fn let mut const struct enum impl trait match use mod pub async await move "
        "ref self Self return if else for while loop break continue where dyn box "
        "unsafe type crate super extern as in st"
    ),
    "rs": _grammar(
        "fn let mut const struct enum impl trait match use mod pub async await move "
        "ref self Self return if else for while loop break continue where dyn box "
        "unsafe type crate super extern as in st"
    ),
    "sql": _grammar(
        "select from where group by order having join left right inner outer on as "
        "insert into values update set delete create table drop alter index and or "
        "not null is in like between case when then else end distinct limit offset "
        "union all count sum avg min max exists primary key foreign references "
        "begin commit rollback",
        comments=("--", "/*"),
        quotes="'\"`",
        case_insensitive=True,
    ),
    "javascript": _grammar(
        "function const let var return if else for while do switch case break "
        "continue new class extends async await import export default try catch "
        "finally throw typeof instanceof null undefined true false this super yield "
        "delete void of in"
    ),
    "js": _grammar(
        "function const let var return if else for while do switch case break "
        "continue new class extends async await import export default try catch "
        "finally throw typeof instanceof null undefined true false this super yield "
        "delete void of in"
    ),
    "typescript": _grammar(
        "function const let var return if else for while do switch case break "
        "continue new class extends async await import export default try catch "
        "finally throw typeof instanceof null undefined true false this super yield "
        "delete void of in interface type enum implements readonly private public "
        "protected namespace declare as"
    ),
    "ts": _grammar(
        "function const let var return if else for while do switch case break "
        "continue new class extends async await import export default try catch "
        "finally throw typeof instanceof null undefined true false this super yield "
        "delete void of in interface type enum implements readonly private public "
        "protected namespace declare as"
    ),
    "go": _grammar(
        "func package import return if else for range switch case default break "
        "continue var const type struct interface map chan go defer select nil true "
        "false goto fallthrough"
    ),
    "bash": _grammar(
        "if then else elif fi case esac for while until do done function return "
        "local export readonly set unset shift source alias echo exit in select time"
    ),
    "sh": _grammar(
        "if then else elif fi case esac for while until do done function return "
        "local export readonly set unset shift source alias echo exit in select time"
    ),
    "zsh": _grammar(
        "if then else elif fi case esac for while until do done function return "
        "local export readonly set unset shift source alias echo exit in select time"
    ),
    "json": _grammar("true false null", comments=("//",)),
    "yaml": _grammar("true false null yes no on off", comments=("#",)),
    "yml": _grammar("true false null yes no on off", comments=("#",)),
    "toml": _grammar("true false", comments=("#",)),
    "c": _grammar(
        "int char float double void long short unsigned signed struct union enum "
        "typedef static const return if else for while do switch case break continue "
        "sizeof goto extern register volatile inline",
        comments=("//", "/*", "*"),
    ),
    "cpp": _grammar(
        "int char float double void long short unsigned signed struct union enum "
        "typedef static const return if else for while do switch case break continue "
        "sizeof goto extern register volatile inline class namespace template public "
        "private protected virtual override new delete nullptr using",
        comments=("//", "/*", "*"),
    ),
    "c++": _grammar(
        "int char float double void long short unsigned signed struct union enum "
        "typedef static const return if else for while do switch case break continue "
        "sizeof goto extern register volatile inline class namespace template public "
        "private protected virtual override new delete nullptr using",
        comments=("//", "/*", "*"),
    ),
    "java": _grammar(
        "public private protected class interface extends implements static final "
        "void int long double float boolean char return if else for while do switch "
        "case break continue new import package try catch throw throws this super "
        "null true false abstract synchronized volatile instanceof",
        comments=("//", "/*", "*"),
    ),
    "ruby": _grammar(
        "def end class module if elsif else unless while until for do return yield "
        "begin rescue ensure require include attr_accessor attr_reader nil true false "
        "self then case when and or not"
    ),
    "rb": _grammar(
        "def end class module if elsif else unless while until for do return yield "
        "begin rescue ensure require include attr_accessor attr_reader nil true false "
        "self then case when and or not"
    ),
    "lua": _grammar(
        "function local if then else elseif end for while repeat until return nil "
        "true false do and or not in",
        comments=("--",),
    ),
}

#: The grammar registry version; every registration bumps it so the
#: highlight cache cannot hand back a line painted by an older grammar.
_version = 0

#: An installed highlighter hook, tried before the built-in grammars.
_hook: Highlighter | None = None


def languages() -> tuple[str, ...]:
    """The language names the built-in registry knows, sorted."""
    return tuple(sorted(_GRAMMARS))


def register_language(
    name: str,
    *,
    keywords: Iterable[str] = (),
    line_comments: Iterable[str] = ("#", "//"),
    quotes: str = "\"'`",
    numbers: bool = True,
    case_insensitive: bool = False,
) -> None:
    """Teach the built-in highlighter a language.

    ``markdown.register_language("zig", keywords={"fn", "pub", ...})`` makes
    a fenced ```` ```zig ```` block colour its keywords, strings, numbers and
    comments instead of falling back to the union keyword set. Registering an
    existing name replaces its grammar.
    """
    global _version
    words = frozenset(word.upper() if case_insensitive else word for word in keywords)
    _GRAMMARS[name.strip().lower()] = Grammar(
        keywords=words,
        line_comments=tuple(line_comments),
        quotes=quotes,
        numbers=numbers,
        case_insensitive=case_insensitive,
    )
    _version += 1


def unregister_language(name: str) -> None:
    """Forget a language, falling back to the default highlight for it."""
    global _version
    if _GRAMMARS.pop(name.strip().lower(), None) is not None:
        _version += 1


@lru_cache(maxsize=512)
def _fence_panel(
    language: str, body: tuple[str, ...], cols: int, dim_style: str, dash_width: int
) -> tuple[str, ...] | None:
    """A fence renderer's framed panel, cached.

    Keyed on the fence body, ``cols``, the active theme's dim style and the
    measured width of the rule glyph, so a theme switch or an ambiguous-width
    change misses; ``register_fence``/``unregister_fence`` clear it.
    """
    renderer = _FENCE_RENDERERS.get(language.strip().lower())
    if renderer is None:
        return None
    rows = renderer(list(body), cols)
    if not rows:
        return None
    return tuple(_framed(language, rows, cols, center=language.strip().lower() == "mermaid"))


def register_fence(name: str, renderer: FenceRenderer) -> None:
    """Register a renderer for ```` ```<name> ```` fences.

    ``renderer(body_lines, cols)`` returns the rows to show (the host frames
    them like a code panel), or ``None`` to decline and let the block render
    as a code panel instead. ``mermaid`` is registered out of the box.
    """
    if not callable(renderer):
        raise TypeError("renderer must be callable")
    _FENCE_RENDERERS[name.strip().lower()] = renderer
    _fence_panel.cache_clear()


def unregister_fence(name: str) -> None:
    """Forget a fence renderer, restoring the plain code panel for it."""
    _FENCE_RENDERERS.pop(name.strip().lower(), None)
    _fence_panel.cache_clear()


def fence_renderers() -> tuple[str, ...]:
    """The language names that have a fence renderer, sorted."""
    return tuple(sorted(_FENCE_RENDERERS))


def _mermaid_fence(body: list[str], cols: int) -> list[str] | None:
    from ctx.term.mermaid import render as render_mermaid

    rows = render_mermaid("\n".join(body), cols)
    if rows is None:
        return None
    # The diagram arrives centred inside ``cols``; the panel centres the whole
    # block (rules included), so hand it the tight rows.
    margin = min((len(row) - len(row.lstrip()) for row in rows if row.strip()), default=0)
    return [row[margin:] for row in rows] if margin else rows


def set_highlighter(highlighter: Highlighter | None) -> None:
    """Install (or clear) a highlighter hook: ``fn(line, language) -> str|None``.

    The hook is offered every code line first; returning ``None`` leaves
    the line to the built-in highlighter. It receives the line with any
    escape bytes removed and must return a styled line (the theme's syntax
    slots are the house style). Registering a hook bumps the highlight
    cache, so the change shows on the next paint.
    """
    global _hook, _version
    if highlighter is not None and not callable(highlighter):
        raise TypeError("highlighter must be callable or None")
    _hook = highlighter
    _version += 1


def pygments_highlighter(*, style: str = "monokai") -> Highlighter:
    """A highlighter hook backed by Pygments.

    Pygments is imported *inside* the returned callable, so a host that
    never asks for it never imports it and ``ctx-term`` stays stdlib-only.
    An install without Pygments falls back to the built-in highlight, and a
    language Pygments does not know falls back the same way.

    ```python
    markdown.set_highlighter(markdown.pygments_highlighter())
    ```
    """
    lexers: dict[str, Any] = {}

    def highlighter(line: str, language: str) -> str | None:
        try:
            from pygments import highlight
            from pygments.formatters import get_formatter_by_name
            from pygments.lexers import get_lexer_by_name
        except ImportError:
            return None
        name = (language or "text").strip().lower() or "text"
        lexer = lexers.get(name)
        if lexer is None:
            try:
                lexer = get_lexer_by_name(name)
            except ValueError:
                return None
            lexers[name] = lexer
        formatter = get_formatter_by_name("terminal256", style=style)
        return highlight(line, lexer, formatter).rstrip("\n")

    return highlighter


#: One laid-out fence line: its highlighted rows and the source line's width.
_LineRows = tuple[tuple[str, ...], int]

#: Per-line layout memos, one per (language, theme, box width, grammar
#: version). A streamed fence hands back the same lines plus a new tail every
#: frame, so the memo turns a frame into lookups plus the new lines' work.
_PANEL_LINES: dict[tuple[str, Any, int, int], dict[tuple[str, int], _LineRows]] = {}
_PANEL_LINES_MAX = 4096
_PANEL_LANGUAGES_MAX = 8


def _panel_memo(
    language: str, theme: Any, cols: int, version: int
) -> dict[tuple[str, int], _LineRows]:
    """The line memo for one panel shape, made on first use."""
    key = (language, theme, cols, version)
    memo = _PANEL_LINES.get(key)
    if memo is None:
        if len(_PANEL_LINES) >= _PANEL_LANGUAGES_MAX:
            _PANEL_LINES.clear()
        memo = _PANEL_LINES[key] = {}
    return memo


def _panel_line(
    line: str, language: str, theme: Any, cols: int, memo, state: int = _BLOCK_NONE
) -> _LineRows:
    """One source line as panel rows, memoized on the line and its block state."""
    # Keyed on ``(line, state)``: the same text is a string body inside a
    # docstring and plain code outside one, and a fence can repeat a line.
    key = (line, state)
    laid = memo.get(key)
    if laid is None:
        width = max(1, cols - 2)
        wrapped = (
            tuple(
                ansi.ellipsis(chunk, width)
                for chunk in ansi.hard_wrap_cached(line.expandtabs(4), width)
            )
            if line
            else ("",)
        )
        painted = []
        chunk_state = state
        grammar = _GRAMMARS.get(language.strip().lower()) if language else None
        for chunk in wrapped:
            if chunk_state:
                painted.append(_highlight(chunk, theme, language, state=chunk_state))
            else:
                painted.append(_highlight(chunk, theme, language))
            chunk_state = _block_state(chunk, grammar, chunk_state)
        laid = (tuple(painted), ansi.width(line))
        if len(memo) >= _PANEL_LINES_MAX:
            memo.clear()
        memo[key] = laid
    return laid


def code_panel(body: list[str], language: str, cols: int) -> list[str]:
    """vx's transcript code panel: ``─ zig ─`` over the code and a rule below.

    Mirrors ``renderCodeBlockForTranscript`` in
    src/ui/render_engine/transcript_blocks.zig: dim rules, no side rails, and
    a panel as wide as the code or its label, whichever is wider.
    """
    code = [line for line in body if not line.startswith("\x00lang:")]
    theme = _theme.current()
    memo = _panel_memo(language, theme, cols, _version)
    rows: list[str] = []
    max_code = 0
    grammar = _GRAMMARS.get(language.strip().lower()) if language else None
    state = _BLOCK_NONE
    for line in code or [""]:
        line_rows, width = _panel_line(line, language, theme, cols, memo, state)
        if width > max_code:
            max_code = width
        rows.extend(line_rows)
        state = _block_state(line, grammar, state)
    label_width = min(ansi.width(language), max(0, cols - 4)) if language else 0
    panel = min(cols, max(6, max_code, label_width + 4))
    if panel <= 0:
        return []
    rows.insert(0, _panel_header(language, panel))
    rows.append(f"{ansi.dim()}{ansi.repeat('─', panel)}{ansi.RESET}")
    return rows


def _panel_header(language: str, panel: int) -> str:
    language = ansi.strip_ansi(language).replace(Escape.ESC, "")
    label = ansi.clip(language, panel - 4) if language else ""
    if language and not label and panel >= 4:
        label = "?"
    if not label:
        return f"{ansi.dim()}{ansi.repeat('─', panel)}{ansi.RESET}"
    fill = max(0, panel - 3 - ansi.width(label))
    return f"{ansi.dim()}─ {label} {ansi.repeat('─', fill)}{ansi.RESET}"


def _framed(language: str, rows: list[str], cols: int, *, center: bool = False) -> list[str]:
    content = max((ansi.width(row) for row in rows), default=0)
    label_width = min(ansi.width(language), max(0, cols - 4)) if language else 0
    panel = min(cols, max(6, content, label_width + 4))
    framed = [
        _panel_header(language, panel),
        *rows,
        f"{ansi.dim()}{ansi.repeat('─', panel)}{ansi.RESET}",
    ]
    if not center:
        return framed
    margin = max(0, (cols - panel) // 2)
    return [" " * margin + row for row in framed]


def _render_code(body: list[str], cols: int) -> list[str]:
    language = ""
    if body and body[0].startswith("\x00lang:"):
        language = body[0][len("\x00lang:") :]
    if language and language.strip().lower() in _FENCE_RENDERERS:
        rows = _fence_panel(
            language, tuple(body[1:]), cols, _theme.current().dim_style, ansi.char_width("─")
        )
        if rows is not None:
            return list(rows)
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


def highlight_line(
    line: str, theme: Any | None = None, *, language: str = "", state: int | None = None
) -> str:
    """One code line, painted. A search hit reads like a line out of a file.

    ``state`` is the block state the previous line ended in (see
    :func:`_block_state`); ``None`` starts outside any block. A caller that
    paints a whole fence passes the returned state on, which is what lets a
    docstring or a ``/* ... */`` span lines.
    """
    return _highlight(
        line, theme if theme is not None else _theme.current(), language, state=state
    )


def _highlight(line: str, theme, language: str = "", *, state: int | None = None) -> str:
    """A quiet vx-style highlight: comments dim, strings and numbers lighter."""
    return _highlight_cached(line, theme, language, state, _version)


@lru_cache(maxsize=16384)
def _highlight_cached(line: str, theme, language: str, state: int | None, version: int) -> str:
    return _highlight_impl(line, theme, language, state)


def _highlight_impl(line: str, theme, language: str, state: int | None = None) -> str:
    line = ansi.strip_ansi(line).replace(Escape.ESC, "")
    if _hook is not None:
        styled = _hook(line, language)
        if styled is not None:
            return styled
    grammar = _GRAMMARS.get(language.strip().lower()) if language else None
    if grammar is not None:
        return _grammar_highlight(line, theme, grammar, state)
    return _plain_highlight(line, theme, state)


#: Characters painted with ``operator_style`` as one run.
_OPERATOR_CHARS = frozenset("+-*/%=<>!&|^~")

#: The union-keyword grammar unknown languages (and indented code) fall back on.
#: Its whole-line prefixes stay in ``_COMMENT_PREFIXES``; only the ones that are
#: real inline comment starters take part mid-line, so ``a * b`` or ``a--b`` is
#: never mistaken for a comment.
_PLAIN_GRAMMAR = Grammar(
    keywords=frozenset(_KEYWORDS),
    line_comments=("#", "//", "/*", "*"),
    quotes="\"'`",
    numbers=True,
)


@lru_cache(maxsize=16384)
def _block_state(line: str, grammar: Grammar | None, state: int = _BLOCK_NONE) -> int:
    """The block state ``line`` ends in, given the one it started in.

    Only two things carry across lines: a ``/* ... */`` comment and a
    triple-quoted string. Both are scanned quote- and comment-aware so a
    ``/*`` inside a string, or a triple quote inside a comment, does not open
    a block that never closes.

    Memoized per (line, grammar, starting state): a panel asks for the state
    after every line on every frame, and a line with no block opener in it
    never changes the state it started in.
    """
    if state == _BLOCK_NONE and "/*" not in line and '"""' not in line and "'''" not in line:
        return _BLOCK_NONE
    comments = grammar.line_comments if grammar is not None else _COMMENT_PREFIXES
    source = line
    i = 0
    n = len(source)
    while i < n:
        if state == _BLOCK_COMMENT:
            end = source.find("*/", i)
            if end == -1:
                return _BLOCK_COMMENT
            i, state = end + 2, _BLOCK_NONE
            continue
        if state in (_BLOCK_TRIPLE['"""'], _BLOCK_TRIPLE["'''"]):
            close = '"""' if state == _BLOCK_TRIPLE['"""'] else "'''"
            end = source.find(close, i)
            if end == -1:
                return state
            i, state = end + 3, _BLOCK_NONE
            continue
        if source.startswith("/*", i) and "/*" in comments:
            # Checked before the line-comment scan: ``/*`` is listed alongside
            # ``//`` in some grammars, and it opens a block, not a line.
            state = _BLOCK_COMMENT
            i += 2
            continue
        if any(source.startswith(prefix, i) for prefix in comments if prefix not in ("*", "/*")):
            # A line comment swallows the rest of the line, blocks included.
            return _BLOCK_NONE
        for triple, code in _BLOCK_TRIPLE.items():
            if source.startswith(triple, i):
                end = source.find(triple, i + 3)
                if end == -1:
                    return code
                i = end + 3
                break
        else:
            i += 1
    return state


def _grammar_highlight(line: str, theme, grammar: Grammar, state: int | None = _BLOCK_NONE) -> str:
    """One line painted by a grammar: comments, strings, numbers, words, operators."""
    syntax = theme.syntax
    reset = ansi.RESET
    stripped = line.lstrip()
    indent = line[: len(line) - len(stripped)]
    comments = grammar.line_comments
    started = _BLOCK_NONE if state is None else state
    if started == _BLOCK_COMMENT:
        return _paint_block_comment(line, theme, started)
    if started in _BLOCK_TRIPLE.values():
        return _paint_block_string(line, theme, started)
    for prefix in comments:
        if stripped.startswith(prefix):
            return f"{indent}{syntax.comment_style}{stripped}{reset}"
    # ``*`` is a block-comment continuation marker: only meaningful at the
    # start of a line, never mid-expression (``a * b``).
    inline = tuple(prefix for prefix in comments if prefix != "*")
    quotes = grammar.quotes
    numbers = grammar.numbers
    insensitive = grammar.case_insensitive
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if line.startswith("/*", i) and "/*" in comments:
            end = line.find("*/", i + 2)
            if end == -1:
                # Opens here and runs past this line: dim the rest of it.
                out.append(f"{syntax.comment_style}{line[i:]}{reset}")
                break
            out.append(f"{syntax.comment_style}{line[i : end + 2]}{reset}")
            i = end + 2
            continue
        for triple in _BLOCK_TRIPLE:
            if line.startswith(triple, i):
                end = line.find(triple, i + 3)
                if end == -1:
                    out.append(f"{syntax.string_style}{line[i:]}{reset}")
                    i = n
                else:
                    out.append(f"{syntax.string_style}{line[i : end + 3]}{reset}")
                    i = end + 3
                break
        else:
            triple = ""
        if triple:
            continue
        if ch in quotes:
            j = i + 1
            while j < n and line[j] != ch:
                j += 2 if line[j] == "\\" else 1
            j = min(j + 1, n)
            out.append(f"{syntax.string_style}{line[i:j]}{reset}")
            i = j
            continue
        if ch == "@" and i + 1 < n and (line[i + 1].isalpha() or line[i + 1] == "_"):
            # A decorator is a name the language colours apart from a call.
            j = i + 1
            while j < n and (line[j].isalnum() or line[j] in "_."):
                j += 1
            out.append(f"{syntax.function_style}{line[i:j]}{reset}")
            i = j
            continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (line[j].isalnum() or line[j] == "_"):
                j += 1
            word = line[i:j]
            if (word.upper() if insensitive else word) in grammar.keywords:
                out.append(f"{syntax.keyword_style}{word}{reset}")
            else:
                k = j
                while k < n and line[k] in " \t":
                    k += 1
                if k < n and line[k] == "(":
                    out.append(f"{syntax.function_style}{word}{reset}")
                else:
                    out.append(word)
            i = j
            continue
        if numbers and ch.isdigit():
            j = i
            # Hex, binary and octal literals keep their letters; everything
            # else is digits with optional underscores, a fraction, an
            # exponent and a unit suffix (``1.5e3f``, ``0xFF``, ``1_000``).
            if ch == "0" and i + 1 < n and line[i + 1] in "xXbBoO":
                j = i + 2
                while j < n and (line[j].isalnum() or line[j] == "_"):
                    j += 1
            else:
                while j < n and (line[j].isdigit() or line[j] in "._"):
                    j += 1
                if j < n and line[j] in "eE" and j + 1 < n:
                    k = j + 1
                    if line[k] in "+-":
                        k += 1
                    if k < n and line[k].isdigit():
                        j = k
                        while j < n and line[j].isdigit():
                            j += 1
                while j < n and line[j].isalpha():
                    j += 1
            out.append(f"{syntax.number_style}{line[i:j]}{reset}")
            i = j
            continue
        if inline and line.startswith(inline, i):
            if line.startswith("/*", i):
                end = line.find("*/", i + 2)
                if end != -1:
                    end += 2
                    out.append(f"{syntax.comment_style}{line[i:end]}{reset}")
                    i = end
                    continue
            out.append(f"{syntax.comment_style}{line[i:]}{reset}")
            break
        if ch in _OPERATOR_CHARS:
            j = i + 1
            while j < n and line[j] in _OPERATOR_CHARS:
                j += 1
            out.append(f"{syntax.operator_style}{line[i:j]}{reset}")
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _paint_block_comment(line: str, theme, state: int) -> str:
    """A line inside ``/* ... */``, or opening the triple-quote that closed it."""
    style = theme.syntax.comment_style
    reset = ansi.RESET
    end = line.find("*/")
    if end == -1:
        return f"{style}{line}{reset}" if line else line
    head, tail = line[: end + 2], line[end + 2 :]
    if not tail.strip():
        return f"{style}{head}{reset}"
    # The block ends mid-line and real code follows: paint it as code.
    return f"{style}{head}{reset}{_grammar_highlight(tail, theme, _PLAIN_GRAMMAR)}"


def _paint_block_string(line: str, theme, state: int) -> str:
    """A line inside a triple-quoted string, strings coloured to the close."""
    style = theme.syntax.string_style
    reset = ansi.RESET
    close = '"""' if state == _BLOCK_TRIPLE['"""'] else "'''"
    end = line.find(close)
    if end == -1:
        return f"{style}{line}{reset}" if line else line
    head, tail = line[: end + 3], line[end + 3 :]
    if not tail.strip():
        return f"{style}{head}{reset}"
    return f"{style}{head}{reset}{_grammar_highlight(tail, theme, _PLAIN_GRAMMAR)}"


def _plain_highlight(line: str, theme, state: int | None = _BLOCK_NONE) -> str:
    stripped = line.lstrip()
    indent = line[: len(line) - len(stripped)]
    if state in (None, _BLOCK_NONE) and stripped.startswith(_COMMENT_PREFIXES):
        return f"{indent}{theme.syntax.comment_style}{stripped}{ansi.RESET}"
    return _grammar_highlight(line, theme, _PLAIN_GRAMMAR, state)


_FENCE_RENDERERS["mermaid"] = _mermaid_fence
