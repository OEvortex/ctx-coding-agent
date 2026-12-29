"""vx's markdown rendering: headings, lists, fences, quotes, rules, tables.

The output rows carry no transcript gutter; the block layer adds vx's
two-column gutter and the ``│ `` command rail.
"""

from __future__ import annotations

import contextvars
import re
from collections.abc import Callable, Sequence
from functools import lru_cache
from html import unescape as _unescape
from typing import cast

from ctx.term import ansi, cache, table
from ctx.term import theme as _theme
from ctx.term.latex import DISPLAY_BREAK, preprocess_latex
from ctx.term.utility import ANSI_RE, INLINE_PLAIN_RUN_RE, OSC_RE, Escape

_FENCE_RE = re.compile(r"^(?P<indent>[ ]{0,3})(?P<marker>`{3,}|~{3,})(?P<info>.*)$")
_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
_RULE_RE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_QUOTE_RE = re.compile(r"^ {0,3}>[ ]?(.*)$")
_BULLET_RE = re.compile(r"^([ \t]*)([-*+•])[ \t]+(.*)$")
_ORDERED_RE = re.compile(r"^([ \t]*)(\d{1,3})[.)][ \t]+(.*)$")
_TABLE_SEP_RE = re.compile(r"^[ \t]*\|?[ \t]*:?-{1,}:?[ \t]*(\|[ \t]*:?-{1,}:?[ \t]*)*\|?[ \t]*$")
_SETEXT_RE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_ENTITY_RE = re.compile(r"&(?:#[0-9]+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9]{1,31});")
_HTML_TAG_RE = re.compile(r"</?[A-Za-z][^>\n]*>")
#: A same-line inline-math span, or a code span (left alone) -- used to keep
#: a bare ``|`` inside math (the divides symbol) out of table splitting.
_MATH_TOKEN_RE = re.compile(r"(`+)[^\n]*?\1|(?<!\\)\$[^$\n]+\$|\\\([^\n]*?\\\)")
_TASK_RE = re.compile(r"^\[(?P<mark>[ xX])\][ \t]+(?P<body>.*)$")
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_HR_HTML_RE = re.compile(r"^<hr\s*/?>$", re.IGNORECASE)
_BR_LINE = "\x00br\x00"


def _fence_match(line: str) -> re.Match | None:
    """``_FENCE_RE`` on *line*, without running the regex when it cannot match.

    A fence opens with a backtick or a tilde within three columns of the
    margin. The render walks every line of the document through this several
    times, so the common line -- no marker anywhere near the start -- is
    answered by looking at its first character instead of by the regex.
    """
    if not line:
        return None
    first = line[0]
    if first not in "`~":
        if first != " ":
            return None
        stripped = line.lstrip(" ")
        if len(line) - len(stripped) > 3 or stripped[:1] not in ("`", "~"):
            return None
    return _FENCE_RE.match(line)


#: How an inline image reads on the render in progress: a dim
#: ``[image: alt]`` placeholder (``"text"``) or nothing at all (``"hide"``).
#: A context variable keeps one render's choice out of another's, and the
#: inline cache keys on it because it changes the output.
_IMAGE_MODE: contextvars.ContextVar[str] = contextvars.ContextVar(
    "markdown_image_mode", default="text"
)

#: What an image with no alt text and no source is called.
_IMAGE_LABEL = "image"

#: How a host draws an image: ``(src, alt, width) -> rows``, normally by
#: calling :mod:`ctx.term.graphics` and painting the result.
ImageRenderer = Callable[[str, str, int], Sequence[str]]

#: A link reference definition, ``[label]: destination``.
_REF_DEF_RE = re.compile(
    r"^ {0,3}\[([^\]\n]+)\]:[ \t]*(<[^>\n]*>|\S+)(?:[ \t]+\"[^\"]*\")?[ \t]*$"
)
#: A footnote definition, ``[^label]: text``.
_FOOT_DEF_RE = re.compile(r"^ {0,3}\[\^([^\]\s]+)\]:[ \t]*(.*)$")
#: A footnote reference, ``[^label]``.
_FOOT_REF_RE = re.compile(r"\[\^([^\]\s]+)\]")
#: An autolink: ``<scheme:...>`` or ``<user@host>``.
_AUTOLINK_RE = re.compile(
    r"<([A-Za-z][A-Za-z0-9+.-]{1,31}:[^<>\s]*|[^<>\s@]+@[^<>\s@]+\.[A-Za-z]{2,})>"
)

#: What starts a bare URL in prose.
_BARE_URLS = ("http://", "https://", "www.")

#: The sentinel a resolved footnote reference becomes inline, carrying the
#: number it was given. Deterministic for a given text, so the inline cache
#: stays honest; ``_inline_impl`` paints it dim.
_FOOT_MARK = "\x00fn:"

_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_BOLD_RE = re.compile(r"\*\*(?!\s)(.+?)(?<!\s)\*\*")
_UNDER_BOLD_RE = re.compile(r"(?<![\w_])__(?!\s)(.+?)(?<!\s)__(?![\w_])")
_ITALIC_RE = re.compile(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])")
_UNDER_ITALIC_RE = re.compile(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])")
_STRIKE_RE = re.compile(r"~~(?!\s)(.+?)(?<!\s)~~")
_LINK_RE = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def _link_destination(text: str, start: int) -> tuple[str, int] | None:
    """Parse a markdown link destination that may be angle-bracketed."""
    n = len(text)
    if start >= n:
        return None
    if text[start] == "<":
        end = text.find(">", start + 1)
        if end == -1:
            return None
        return text[start + 1 : end], end + 1
    j = start
    depth = 0
    while j < n:
        ch = text[j]
        if ch in " \t\n":
            break
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                break
            depth -= 1
        j += 1
    if j == start:
        return None
    return text[start:j], j


def _image_destination(text: str, start: int) -> tuple[str, int] | None:
    """An image destination, which -- unlike a link's -- may be empty."""
    j = start
    n = len(text)
    while j < n and text[j] in " \t":
        j += 1
    if j < n and text[j] == ")":
        return "", j
    return _link_destination(text, start)


_BRACKET_RE = re.compile(r"[\[\]\\]")


def _bracket_matches(text: str) -> dict[int, int]:
    """The index of the matching ``]`` for every ``[`` in *text*.

    One stack pass over the bracket characters (found at C speed) replaces a
    per-``[`` rescan of the rest of the string: a paragraph full of brackets
    took a hundred milliseconds a render, every frame of a stream.
    """
    matches: dict[int, int] = {}
    stack: list[int] = []
    skip = -1
    for m in _BRACKET_RE.finditer(text):
        at = m.start()
        if at < skip:
            continue
        ch = text[at]
        if ch == "\\":
            skip = at + 2
        elif ch == "[":
            stack.append(at)
        elif stack:
            matches[stack.pop()] = at
    return matches


def _markup_tag_end(text: str, i: int) -> int | None:
    """End of the raw HTML tag/comment at *i*, or ``None``.

    Angle-bracket autolinks (``<https://…>``) are not tags; returning
    ``None`` there lets the autolink branch handle the URL.
    """
    if text.startswith("<!--", i):
        end = text.find("-->", i + 4)
        return end + 3 if end != -1 else None
    m = _HTML_TAG_RE.match(text, i)
    if not m:
        return None
    inner = m.group(0)[1:].lstrip("/")
    if inner.lower().startswith(("http://", "https://")):
        return None
    return m.end()


def _span_end(text: str, i: int, dead: set[str]) -> int | None:
    """End of the emphasis/strike span ``_inline_impl`` would open at *i*.

    Mirrors that parser's eligibility rules so table splitting keeps a
    span's pipes inside its cell exactly when the rendered cell would
    style the span. *dead* holds single markers with no closer left in
    *text*, the same short-circuit the inline parser uses.
    """
    if text.startswith("**", i) or text.startswith("__", i):
        mark = text[i : i + 2]
        end = text.find(mark, i + 2)
        return end + 2 if end > i + 2 else None
    if text.startswith("~~", i):
        end = text.find("~~", i + 2)
        return end + 2 if end > i + 2 else None
    ch = text[i]
    if ch not in "*_" or ch in dead:
        return None
    n = len(text)
    if i + 1 >= n or text[i + 1] in " \t":
        return None
    if ch == "_" and i > 0 and (text[i - 1].isalnum() or text[i - 1] == "_"):
        return None
    found = -1
    end = text.find(ch, i + 1)
    while end != -1:
        if not text[end - 1].isspace():
            if ch == "_" and end + 1 < n and (text[end + 1].isalnum() or text[end + 1] == "_"):
                end = text.find(ch, end + 1)
                continue
            found = end
            break
        end = text.find(ch, end + 1)
    if found == -1:
        dead.add(ch)
        return None
    return found + 1 if found > i + 1 else None


_INLINE_DEPTH: contextvars.ContextVar[int] = contextvars.ContextVar(
    "markdown_inline_depth", default=0
)

#: The paragraph the inline parse is still growing: ``(generation, image mode,
#: text, styled prefix, resume index)``. A streamed delta makes a text that
#: the last one starts, and every decision before the resume index was
#: already final, so the next frame parses only the tail.
_inline_lane: tuple[int, str, str, str, int] | None = None


def _inline(text: str) -> str:
    """Inline markdown to ANSI, memoized per paint generation.

    A streamed token re-renders the whole reply, but every finished paragraph,
    heading and table cell produces the same styled text again -- the cache
    turns those repeats into dict lookups. The generation is part of the key
    because the output embeds the active theme's escapes.
    """
    depth = _INLINE_DEPTH.get()
    token = _INLINE_DEPTH.set(depth + 1)
    try:
        return _inline_cached(text, cache.generation(), _IMAGE_MODE.get(), depth == 0)
    finally:
        _INLINE_DEPTH.reset(token)


@lru_cache(maxsize=16384)
def _inline_cached(text: str, generation: int, image_mode: str, top: bool) -> str:
    global _inline_lane
    if not top:
        return "".join(_inline_scan(text, 0)[0])
    lane = _inline_lane
    if (
        lane is not None
        and lane[0] == generation
        and lane[1] == image_mode
        and text.startswith(lane[2])
    ):
        prefix, cut = lane[3], lane[4]
        if text == lane[2] and cut >= len(text):
            return prefix
        out, risk_at, stable = _inline_scan(text, cut)
        _inline_lane = (generation, image_mode, text, prefix + "".join(out[:stable]), risk_at)
        return prefix + "".join(out)
    out, risk_at, stable = _inline_scan(text, 0)
    _inline_lane = (generation, image_mode, text, "".join(out[:stable]), risk_at)
    return "".join(out)


def _inline_impl(text: str) -> str:
    """Inline markdown to ANSI (code, links/images, emphasis, autolinks)."""
    return "".join(_inline_scan(text, 0)[0])


def _inline_scan(text: str, start: int = 0) -> tuple[list[str], int, int]:
    """Parse ``text[start:]``; return its pieces, the resume index, and how
    many of those pieces are final.

    The resume index is the first position whose decision looked past the end
    of ``text`` (an unclosed ``**``, a half-typed link, a URL running to the
    last character). Everything before it parses the same way when more text
    is appended, so a streamed paragraph re-parses only the tail. A text with
    no such position returns ``len(text)`` and the full piece count.
    """
    t = _theme.current()
    fragment = text[start:] if start else text
    #: The character before the fragment: a resumed scan has to check it to
    #: keep ``snake_case`` words and URL boundaries read the same.
    before = text[start - 1] if start > 0 else ""
    out: list[str] = []
    i = 0
    n = len(fragment)
    brackets = _bracket_matches(fragment) if "[" in fragment else {}
    #: The two sentinels this pass recognises both start with NUL, and a
    #: paragraph carries neither (both are split out before it gets here), so
    #: one scan answers for every character in the loop.
    sentinels = "\x00" in fragment
    #: Emphasis markers with no eligible closer left in *fragment*: closers are
    #: opener-independent, so a marker that failed once fails for every later
    #: opener too, and rescanning the rest of the paragraph for each ``*``
    #: was quadratic on star-heavy text.
    dead_emphasis: set[str] = set()
    risk_at = len(text)
    stable = 0
    risky_seen = False

    def risky(at: int) -> None:
        nonlocal risk_at, stable, risky_seen
        if not risky_seen:
            risky_seen = True
            risk_at = start + at
            stable = len(out)

    while i < n:
        plain = INLINE_PLAIN_RUN_RE.match(fragment, i)
        if plain is not None:
            out.append(plain.group(0))
            i = plain.end()
            continue
        ch = fragment[i]
        if ch == Escape.ESC:
            # Source text never carries escapes of its own; drop any it
            # arrived with instead of letting them style the transcript.
            m = OSC_RE.match(fragment, i) or ANSI_RE.match(fragment, i)
            if m is None:
                risky(i)
                i += 1
            else:
                i = m.end()
            continue
        if sentinels and ch == "\x00":
            if fragment.startswith(_BR_LINE, i):
                out.append("\n")
                i += len(_BR_LINE)
                continue
            if fragment.startswith(_FOOT_MARK, i):
                end = fragment.find("\x00", i + len(_FOOT_MARK))
                if end != -1:
                    out.append(f"{t.dim_style}[{fragment[i + len(_FOOT_MARK) : end]}]{ansi.RESET}")
                    i = end + 1
                    continue
            risky(i)
        if ch == "\\":
            if i + 1 < n and fragment[i + 1] in "\\`*_{}[]()#+-.!|>~":
                out.append(fragment[i + 1])
                i += 2
                continue
            if i + 1 >= n:
                risky(i)
        if ch == "`":
            # Multi-backtick code span.
            tick_end = i
            while tick_end < n and fragment[tick_end] == "`":
                tick_end += 1
            ticks = fragment[i:tick_end]
            end = fragment.find(ticks, tick_end)
            if end != -1:
                code = ansi.strip_ansi(fragment[tick_end:end]).replace(Escape.ESC, "")
                if len(code) >= 2 and code[0] == " " and code[-1] == " ":
                    code = code[1:-1]
                out.append(f"{t.inline_code_open}{code}{t.inline_code_close}")
                i = end + len(ticks)
                continue
            risky(i)
        if ch == "!":
            if i + 1 >= n:
                risky(i)
            elif fragment[i + 1] == "[":
                close = brackets.get(i + 1)
                if close is None:
                    risky(i)
                elif close + 1 < n and fragment[close + 1] == "(":
                    dest = _image_destination(fragment, close + 2)
                    if dest is None:
                        risky(i)
                    else:
                        url, after = dest
                        if after < n and fragment[after] == ")":
                            if _IMAGE_MODE.get() != "hide":
                                alt = ansi.strip_ansi(fragment[i + 2 : close]).replace(
                                    Escape.ESC, ""
                                )
                                out.append(_image_placeholder(alt, url))
                            i = after + 1
                            continue
                        if after >= n:
                            risky(i)
                elif close + 1 >= n:
                    risky(i)
        if ch == "[":
            close = brackets.get(i)
            if close is None:
                risky(i)
            elif close + 1 < n and fragment[close + 1] == "(":
                dest = _link_destination(fragment, close + 2)
                if dest is None:
                    risky(i)
                else:
                    url, after = dest
                    if after < n and fragment[after] == ")":
                        label = _inline(fragment[i + 1 : close])
                        link = (
                            f"{t.link_style}{ansi.UNDERLINE}{label}"
                            f"{ansi.UNDERLINE_OFF}{Escape.FG_DEFAULT}"
                        )
                        out.append(ansi.osc8(url, link))
                        i = after + 1
                        continue
                    if after >= n:
                        risky(i)
            elif close + 1 >= n:
                risky(i)
        if ch == "&":
            m = _ENTITY_RE.match(fragment, i)
            if m:
                out.append(_unescape(m.group(0)))
                i = m.end()
                continue
            risky(i)
        if ch == "<":
            auto = _AUTOLINK_RE.match(fragment, i)
            if auto is not None:
                target = auto.group(1)
                href = target if ":" in target else f"mailto:{target}"
                label = target[7:] if target.startswith("mailto:") else target
                link = (
                    f"{t.link_style}{ansi.UNDERLINE}{label}{ansi.UNDERLINE_OFF}{Escape.FG_DEFAULT}"
                )
                out.append(ansi.osc8(href, link))
                i = auto.end()
                continue
            tag_end = _markup_tag_end(fragment, i)
            if tag_end is not None:
                # Raw HTML passes through as its inner text, tags dropped.
                i = tag_end
                continue
            risky(i)
        if ch in "*_~":
            if fragment.startswith("**", i) or fragment.startswith("__", i):
                mark = fragment[i : i + 2]
                end = fragment.find(mark, i + 2)
                if end > i + 2:
                    out.append(f"{ansi.BOLD}{_inline(fragment[i + 2 : end])}{ansi.DIM_OFF}")
                    i = end + 2
                    continue
                if end == -1:
                    risky(i)
            if ch == "~":
                if fragment.startswith("~~", i):
                    end = fragment.find("~~", i + 2)
                    if end > i + 2:
                        out.append(
                            f"{Escape.STRIKE}{_inline(fragment[i + 2 : end])}{Escape.STRIKE_OFF}"
                        )
                        i = end + 2
                        continue
                    if end == -1:
                        risky(i)
                elif i + 1 >= n:
                    risky(i)
        if ch in "*_" and i + 1 >= n:
            # A lone marker at the very end may open a span once text arrives.
            risky(i)
        if (
            (ch == "*" or ch == "_")
            and ch not in dead_emphasis
            and i + 1 < n
            and fragment[i + 1] not in " \t"
        ):
            # Basic delimiter rule: avoid mid-word _ for snake_case.
            prev = fragment[i - 1] if i > 0 else before
            if ch == "_" and (prev.isalnum() or prev == "_"):
                out.append(ch)
                i += 1
                continue
            found = -1
            end = fragment.find(ch, i + 1)
            while end != -1:
                if not fragment[end - 1].isspace():
                    if (
                        ch == "_"
                        and end + 1 < n
                        and (fragment[end + 1].isalnum() or fragment[end + 1] == "_")
                    ):
                        end = fragment.find(ch, end + 1)
                        continue
                    found = end
                    break
                end = fragment.find(ch, end + 1)
            if found == -1:
                dead_emphasis.add(ch)
                risky(i)
            if found > i + 1:
                if ch == "_" and found + 1 >= n:
                    # The character after a closing underscore decides whether
                    # it closes at all (snake_case), and has not arrived yet.
                    risky(i)
                out.append(f"{ansi.ITALIC}{_inline(fragment[i + 1 : found])}{ansi.ITALIC_OFF}")
                i = found + 1
                continue
        prev = fragment[i - 1] if i > 0 else before
        if fragment.startswith(_BARE_URLS, i) and not (prev.isalnum() or prev in "_[("):
            j = i
            while j < n and fragment[j] not in " \t\n<>\"'":
                j += 1
            if j == n:
                risky(i)
            url = fragment[i:j]
            trail = ""
            while url and url[-1] in ".,;:!?)]}":
                # Keep balanced parens in URLs like Wikipedia links.
                if url[-1] == ")" and url.count("(") >= url.count(")"):
                    break
                trail = url[-1] + trail
                url = url[:-1]
            bare = url.startswith("www.")
            if len(url) > 8 or (bare and "." in url[4:]):
                href = f"https://{url}" if bare else url
                link = (
                    f"{t.link_style}{ansi.UNDERLINE}{url}{ansi.UNDERLINE_OFF}{Escape.FG_DEFAULT}"
                )
                out.append(ansi.osc8(href, link))
                if trail:
                    out.append(trail)
                i += len(url) + len(trail)
                continue
        elif (
            ch in "hw"
            and n - i <= 7
            and (i == 0 or not (fragment[i - 1].isalnum() or fragment[i - 1] in "_[("))
        ):
            # The tail spells the start of a bare URL: it becomes a link the
            # moment the rest of the scheme arrives.
            tail = fragment[i:]
            if any(url.startswith(tail) for url in _BARE_URLS):
                risky(i)
        out.append(ch)
        i += 1
    if not risky_seen:
        return out, len(text), len(out)
    return out, risk_at, stable


def _link_markup(text: str, url: str) -> str:
    """``[text](url)``, angle-bracketing a destination that needs it."""
    if (" " in url or "\t" in url or url.count("(") != url.count(")")) and ">" not in url:
        return f"[{text}](<{url}>)"
    return f"[{text}]({url})"


def _collect_definitions(lines: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    """Take the link and footnote definitions out of *lines* in one pass.

    A definition line is not part of the prose around it, so it is blanked
    rather than deleted: the blank line keeps the paragraphs on either
    side apart, as GFM does. Fenced code is left alone -- a line in a code
    block that looks like a definition is code.
    """
    links: dict[str, str] = {}
    notes: dict[str, str] = {}
    in_fence = False
    fence_char = ""
    fence_len = 0
    for index, raw in enumerate(lines):
        fm = _fence_match(raw)
        if in_fence:
            if (
                fm
                and fm.group("marker")[0] == fence_char
                and len(fm.group("marker")) >= fence_len
                and not fm.group("info").strip()
            ):
                in_fence = False
            continue
        if fm:
            in_fence = True
            fence_char = fm.group("marker")[0]
            fence_len = len(fm.group("marker"))
            continue
        if ":" not in raw:
            continue
        note = _FOOT_DEF_RE.match(raw)
        if note:
            notes.setdefault(note.group(1).lower(), note.group(2).strip())
            lines[index] = ""
            continue
        link = _REF_DEF_RE.match(raw)
        if link:
            label = " ".join(link.group(1).split()).lower()
            url = link.group(2)
            if url.startswith("<") and url.endswith(">"):
                url = url[1:-1]
            if label:
                links.setdefault(label, url)
                lines[index] = ""
    return links, notes


def _resolve_refs(
    line: str, links: dict[str, str], notes: dict[str, str], numbers: dict[str, int]
) -> str:
    """Rewrite one line's footnote and reference-link uses in place.

    Code spans and backslash escapes are skipped; a reference with no
    matching definition is left exactly as written.
    """
    brackets = _bracket_matches(line)
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and i + 1 < n:
            out.append(line[i : i + 2])
            i += 2
            continue
        if ch == "`":
            tick_end = i
            while tick_end < n and line[tick_end] == "`":
                tick_end += 1
            ticks = line[i:tick_end]
            end = line.find(ticks, tick_end)
            if end == -1:
                out.append(ticks)
                i = tick_end
            else:
                end += len(ticks)
                out.append(line[i:end])
                i = end
            continue
        if ch == "[" and (close := brackets.get(i)) is not None:
            label = line[i + 1 : close]
            if label.startswith("^"):
                key = label[1:].strip().lower()
                if key in notes:
                    number = numbers.setdefault(key, len(numbers) + 1)
                    out.append(f"{_FOOT_MARK}{number}\x00")
                    i = close + 1
                    continue
            elif close + 1 < n and line[close + 1] == "[":
                ref_end = brackets.get(close + 1)
                if ref_end is not None:
                    ref = line[close + 2 : ref_end].strip() or label
                    url = links.get(" ".join(ref.split()).lower())
                    if url is not None:
                        out.append(_link_markup(label, url))
                        i = ref_end + 1
                        continue
        out.append(ch)
        i += 1
    return "".join(out)


def _apply_references(
    lines: list[str], links: dict[str, str], notes: dict[str, str], numbers: dict[str, int]
) -> None:
    """Resolve references line by line, leaving fenced code untouched."""
    in_fence = False
    fence_char = ""
    fence_len = 0
    for index, raw in enumerate(lines):
        fm = _fence_match(raw)
        if in_fence:
            if (
                fm
                and fm.group("marker")[0] == fence_char
                and len(fm.group("marker")) >= fence_len
                and not fm.group("info").strip()
            ):
                in_fence = False
            continue
        if fm:
            in_fence = True
            fence_char = fm.group("marker")[0]
            fence_len = len(fm.group("marker"))
            continue
        if "[" in raw and "\x00" not in raw:
            lines[index] = _resolve_refs(raw, links, notes, numbers)


def _footnote_bodies(
    notes: dict[str, str], numbers: dict[str, int], links: dict[str, str]
) -> dict[str, str]:
    """Each referenced note's text, with its own references resolved.

    A note may itself carry a reference link or cite another footnote, which
    only gets a number once the note is read. Resolving note by note until
    nothing new appears keeps that numbering in reading order.
    """
    bodies: dict[str, str] = {}
    while True:
        fresh = [key for key in numbers if key not in bodies]
        if not fresh:
            return bodies
        for key in fresh:
            bodies[key] = _resolve_refs(notes[key], links, notes, numbers)


def _footnote_rows(bodies: dict[str, str], numbers: dict[str, int], cols: int) -> list[str]:
    """The numbered block every referenced footnote collects into."""
    rows: list[str] = []
    for key, number in numbers.items():
        marker = f"{ansi.dim()}[{number}]{ansi.RESET}"
        width = max(1, cols - ansi.width(marker) - 1)
        body = _wrap_fit(_inline(bodies.get(key, "")), width)
        for index, row in enumerate(body):
            line = f"{marker} {row}" if index == 0 else " " * (ansi.width(marker) + 1) + row
            rows.append(ansi.clip(line, cols))
    return rows


def _wrap_fit(text: str, cols: int) -> list[str]:
    """Word-wrap to ``cols``, cutting a glyph wider than the row."""
    width = max(0, int(cols))
    return [ansi.ellipsis(row, width) for row in ansi.wrap_cached(text, width)] or [""]


def _image_label(alt: str, src: str) -> str:
    """What an image is called when it has to read as text."""
    return " ".join(alt.split()) or src.strip() or _IMAGE_LABEL


def _image_placeholder(alt: str, src: str) -> str:
    """The dim ``[image: alt]`` an image shows when no hook draws it."""
    label = _image_label(alt, src)
    return f"{_theme.current().dim_style}[image: {label}]{ansi.RESET}"


def _standalone_image(line: str) -> tuple[str, str] | None:
    """``(src, alt)`` when *line* is nothing but one image, else ``None``."""
    text = line.strip()
    if not text.startswith("!["):
        return None
    close = _bracket_matches(text).get(1)
    if close is None or close + 1 >= len(text) or text[close + 1] != "(":
        return None
    dest = _image_destination(text, close + 2)
    if dest is None or dest[1] >= len(text) or text[dest[1]] != ")":
        return None
    if text[dest[1] + 1 :].strip():
        return None
    return dest[0], text[2:close]


def _image_rows(src: str, alt: str, width: int, images: object) -> list[str]:
    """The rows an image occupies on its own line of a paragraph.

    *images* is the render's hook: a callable ``(src, alt, width) -> rows``
    that draws it (``ctx.term.graphics`` is the host's tool), ``"hide"`` for
    nothing at all, or ``None`` for the built-in dim placeholder.
    """
    if images is None:
        return [ansi.ellipsis(_image_placeholder(alt, src), max(1, width))]
    if isinstance(images, str):
        return []
    return list(cast(ImageRenderer, images)(src, alt, width))


def _task_prefix(body: str) -> tuple[str | None, str]:
    m = _TASK_RE.match(body)
    if not m:
        return None, body
    mark = "x" if m.group("mark").lower() == "x" else " "
    return f"[{mark}]", m.group("body")


_TASK_RE = re.compile(r"^\[([ xX])\][ \t]+(.*)$")


def _checkbox(indent: int, mark: str, body: str, done: bool, cols: int) -> list[str]:
    """A task row: ``☑ title``, with a finished task dimmed."""
    t = _theme.current()
    lead = " " * indent
    style = t.dim_style if done else ""
    tail = ansi.RESET if done else ""
    marker = f"{t.dim_style}{mark}{ansi.RESET} "
    prefix_w = indent + ansi.width(mark) + 1
    rows = _wrap_fit(body, max(1, cols - prefix_w))
    out: list[str] = []
    for index, row in enumerate(rows):
        if index == 0:
            out.append(ansi.clip(f"{lead}{marker}{style}{row}{tail}", cols))
        else:
            out.append(ansi.clip(" " * prefix_w + f"{style}{row}{tail}", cols))
    return out


def _bullet(indent: int, body: str, cols: int) -> list[str]:
    lead = " " * indent
    task, body = _task_prefix(body)
    marker_text = f"{task} " if task else "• "
    marker = f"{ansi.dim()}{marker_text}{ansi.RESET}"
    prefix_w = indent + ansi.width(marker_text)
    rows = _wrap_fit(body, max(1, cols - prefix_w))
    out = []
    for i, r in enumerate(rows):
        if i == 0:
            out.append(ansi.clip(lead + marker + r, cols))
        else:
            out.append(ansi.clip(" " * prefix_w + r, cols))
    return out


def _ordered(indent: int, number: str, body: str, cols: int) -> list[str]:
    lead = " " * indent
    marker_text = f"{number})"
    field = max(4, len(marker_text))
    pad = " " * (field - len(marker_text))
    marker = f"{pad}{ansi.dim()}{marker_text}{ansi.RESET}"
    prefix_w = indent + field + 1
    rows = _wrap_fit(body, max(1, cols - prefix_w))
    out = []
    for i, r in enumerate(rows):
        if i == 0:
            out.append(ansi.clip(lead + marker + " " + r, cols))
        else:
            out.append(ansi.clip(" " * prefix_w + r, cols))
    return out


def _quote_block(
    lines_in: list[str],
    cols: int,
    *,
    streaming: bool = False,
    images: ImageRenderer | str | None = None,
) -> list[str]:
    """Render quoted content with a dim rail, supporting nested markdown."""
    rail = f"{ansi.dim()}│ {ansi.RESET}"
    if cols <= 2:
        return [ansi.clip(rail.rstrip(), max(0, cols))]
    inner_width = cols - 2
    inner = render("\n".join(lines_in), inner_width, streaming=streaming, images=images)
    if not inner:
        return [rail.rstrip()]
    return [ansi.clip(f"{rail}{r}", cols) if r else rail.rstrip() for r in inner]


#: vx draws a horizontal rule narrower than the transcript
#: (ansi.horizontal_rule_width), so it reads as a break, not a divider.
RULE_WIDTH = 60


def _rule(cols: int) -> str:
    width = min(max(1, cols), RULE_WIDTH)
    return f"{ansi.dim()}{ansi.repeat('─', width)}{ansi.RESET}"


def _table_alignments(sep_line: str, columns: int) -> list[str]:
    cells = [c.strip() for c in _split_row(sep_line)]
    aligns: list[str] = []
    for i in range(columns):
        cell = cells[i] if i < len(cells) else ""
        left = cell.startswith(":")
        right = cell.endswith(":")
        if left and right:
            aligns.append("center")
        elif right:
            aligns.append("right")
        else:
            aligns.append("left")
    return aligns


def _cell_markup(cell: str) -> str:
    """One table cell, styled, with its ``<br>``s as hard line breaks.

    Tabs expand in-cell because the terminal's tab stops are row-absolute
    and would tear the column alignment; only spaces/tabs are stripped at
    the edges, so NBSP padding survives. ``_inline`` turns the hard-break
    sentinel into a newline, which the table renderer keeps as a break.
    """
    text = cell.strip(" \t")
    return _inline(text.expandtabs(ansi.TAB_CELLS))


def _render_table(
    rows: list[Sequence[str]], sep_line: str | None, cols: int, *, streaming: bool = False
) -> list[str]:
    key = tuple(tuple(row) for row in rows)
    return list(_render_table_cached(key, sep_line, cols, cache.generation(), _IMAGE_MODE.get()))


@lru_cache(maxsize=2048)
def _render_table_cached(
    rows: tuple[tuple[str, ...], ...],
    sep_line: str | None,
    cols: int,
    generation: int,
    image_mode: str,
) -> tuple[str, ...]:
    """Render a markdown table through :func:`ctx.term.table.render`.

    Cells are styled inline first, so code spans, bold and links survive,
    then measured and laid out by the table renderer: columns keep their
    natural width, and a table wider than the pane shrinks every column in
    proportion to its width, a shrunk cell wrapping its text over as many
    rows as it needs. Alignment comes from the delimiter row's colons.

    Memoized on the styled cells, because a streaming reply re-renders
    every finished table on every frame. ``streaming`` used to narrow the
    widths by hand; it no longer needs to -- the shrink keeps every row
    inside ``cols`` whatever has arrived -- and is accepted and ignored.
    """
    if not rows:
        return ()
    cols = max(1, cols)
    # The separator (or, failing that, the header row) fixes the column
    # count, as in GFM. A stray unescaped ``|`` inside a cell -- common in
    # generated text like ``label | description | metadata`` -- is content
    # of the last column, rejoined below, not a phantom column that steals
    # width from every other row and spills past the terminal edge.
    columns = max(1, len(_split_row(sep_line))) if sep_line else max(1, len(rows[0]))
    normalized: list[list[str]] = []
    for r in rows:
        if len(r) > columns:
            r = [*r[: columns - 1], " | ".join(c.strip(" \t") for c in r[columns - 1 :])]
        normalized.append(list(r) + [""] * (columns - len(r)))
    aligns = _table_alignments(sep_line or "", columns)
    cells = [[_cell_markup(c) for c in r] for r in normalized]
    return tuple(table.render(cells, cols, headers=True, align=aligns))


@lru_cache(maxsize=8192)
def _split_row(line: str) -> tuple[str, ...]:
    """Split a table row on separator pipes only.

    A pipe escaped as ``\\|`` or inside an inline code span, link or
    image, emphasis span, autolink, or raw HTML tag is cell content,
    not a separator: ``_inline`` later unescapes ``\\|`` to ``|`` and
    styles the span. Construct recognition mirrors ``_inline_impl``,
    so splitting and rendering agree on what belongs to a cell.

    A row is split several times per render -- to count its cells, to
    find the delimiter row, then to lay it out -- so the result is
    memoized; it is a tuple because every caller reads it.
    """
    body = line.strip()
    if "http" not in body and "www." not in body and not any(c in body for c in "`\\[*_~<"):
        if body.startswith("|"):
            body = body[1:]
        if body.endswith("|"):
            body = body[:-1]
        return tuple(body.split("|"))
    brackets = _bracket_matches(body) if "[" in body else {}
    dead_emphasis: set[str] = set()
    cells: list[str] = []
    current: list[str] = []
    trailing_separator = False
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch == "\\" and i + 1 < n:
            current.append(body[i : i + 2])
            i += 2
        elif ch == "`":
            tick_end = i
            while tick_end < n and body[tick_end] == "`":
                tick_end += 1
            ticks = body[i:tick_end]
            end = body.find(ticks, tick_end)
            if end == -1:
                current.append(ticks)
                i = tick_end
            else:
                end += len(ticks)
                # At table level ``\|`` is the escaped-pipe form even in
                # code spans; the backslash is not part of the content.
                current.append(body[i:end].replace("\\|", "|"))
                i = end
        elif ch == "<" and (tag_end := _markup_tag_end(body, i)) is not None:
            current.append(body[i:tag_end])
            i = tag_end
        elif ch == "[":
            close = brackets.get(i)
            dest = None
            if close is not None and close + 1 < n and body[close + 1] == "(":
                dest = _link_destination(body, close + 2)
            if dest is not None and dest[1] < n and body[dest[1]] == ")":
                current.append(body[i : dest[1] + 1])
                i = dest[1] + 1
            else:
                current.append(ch)
                i += 1
        elif ch in "*_~" and (span_end := _span_end(body, i, dead_emphasis)) is not None:
            current.append(body[i:span_end])
            i = span_end
        elif body.startswith(_BARE_URLS, i) and (
            i == 0 or not (body[i - 1].isalnum() or body[i - 1] in "_[(")
        ):
            j = i
            while j < n and body[j] not in " \t\n<>\"'":
                j += 1
            current.append(body[i:j])
            i = j
        elif ch == "|":
            cells.append("".join(current))
            current = []
            i += 1
            trailing_separator = True
            continue
        else:
            current.append(ch)
            i += 1
        trailing_separator = False
    cells.append("".join(current))
    if body.startswith("|") and cells and not cells[0]:
        cells.pop(0)
    if trailing_separator and cells and not cells[-1]:
        cells.pop()
    return tuple(cells) if cells else ("",)


def _html_breaks(line: str) -> str:
    """Replace safe <br> tags outside code spans with a hard-break sentinel."""
    if "<" not in line or not _BR_RE.search(line):
        return line
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "`":
            tick_end = i
            while tick_end < n and line[tick_end] == "`":
                tick_end += 1
            ticks = line[i:tick_end]
            end = line.find(ticks, tick_end)
            if end != -1:
                end += len(ticks)
                out.append(line[i:end])
                i = end
                continue
        if ch == "<":
            m = _BR_RE.match(line, i)
            if m:
                out.append(_BR_LINE)
                i = m.end()
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _protect_pipes(text: str) -> str:
    """Turn bare ``|`` inside same-line inline math into the divides mark.

    Inside ``$...$`` a pipe is the divides symbol, not a table-cell
    separator, but LaTeX conversion strips the delimiters before table
    splitting ever sees the line. Fenced code and code spans are left
    alone.
    """
    if "|" not in text:
        # No cell separator anywhere: nothing can be protected, and a prose
        # document should not be walked line by line or copied out again.
        return text
    out: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if "|" not in raw or ("$" not in raw and "`" not in raw and "\\(" not in raw):
            # A pipe is only a divisor inside math or a code span, and a line
            # with neither holds none of those.
            out.append(raw)
            continue
        fm = _fence_match(raw)
        if in_fence:
            out.append(raw)
            if (
                fm
                and fm.group("marker")[0] == fence_char
                and len(fm.group("marker")) >= fence_len
                and not fm.group("info").strip()
            ):
                in_fence = False
            continue
        if fm:
            in_fence = True
            fence_char = fm.group("marker")[0]
            fence_len = len(fm.group("marker"))
            out.append(raw)
            continue
        out.append(
            _MATH_TOKEN_RE.sub(
                lambda m: m.group(0) if m.group(1) else m.group(0).replace("|", "∣"), raw
            )
        )
    return "\n".join(out)


def _table_segments(table_rows: list[str]) -> list[list[str]]:
    """Split collected table lines at each fresh header+separator pair.

    Only the row right after a header is that table's separator; a
    separator-shaped row later in the body is data, kept verbatim.
    """
    segments: list[list[str]] = []
    current: list[str] = []
    has_sep = False
    for index, row in enumerate(table_rows):
        is_sep = bool(_TABLE_SEP_RE.match(row))
        if (
            current
            and has_sep
            and not is_sep
            and index + 1 < len(table_rows)
            and _TABLE_SEP_RE.match(table_rows[index + 1])
            and len(_split_row(row)) == len(_split_row(table_rows[index + 1]))
        ):
            segments.append(current)
            current = [row]
            has_sep = False
            continue
        current.append(row)
        if is_sep and len(current) == 2:
            has_sep = True
    if current:
        segments.append(current)
    return segments


def _table_indent(segment: list[str], cols: int) -> int:
    """Common leading indent of a table's lines, capped to fit *cols*.

    A table nested under a list item keeps the item's indent instead of
    flushing to the margin.
    """
    indent = cols
    for line in segment:
        stripped = line.lstrip(" \t")
        indent = min(indent, len(line[: len(line) - len(stripped)].expandtabs(4)))
    return min(max(0, indent), 3, max(0, cols - 1))


def render(
    text: str, cols: int, *, streaming: bool = False, images: ImageRenderer | str | None = None
) -> list[str]:
    """Render markdown to styled rows (no gutter, no trailing blanks).

    *images* decides what ``![alt](src)`` becomes. ``None`` draws a dim
    ``[image: alt]`` placeholder that is clipped to the width; ``"hide"``
    drops it; a callable ``(src, alt, width) -> rows`` draws it, and is
    asked only when the image stands alone in its paragraph, where it has
    a width of its own. Anywhere inline -- inside a list item, a table
    cell, a sentence -- an image reads as the placeholder text, since the
    columns around it are not known until the row is wrapped.
    """
    if images is not None and images != "hide" and not callable(images):
        raise TypeError("images must be None, 'hide', or a callable(src, alt, width)")
    token = _IMAGE_MODE.set("hide" if isinstance(images, str) else "text")
    try:
        return _render(text, cols, streaming=streaming, images=images)
    finally:
        _IMAGE_MODE.reset(token)


def _render(
    text: str, cols: int, *, streaming: bool, images: ImageRenderer | str | None
) -> list[str]:
    # LaTeX math becomes Unicode before line splitting so multi-line
    # ``$$...$$`` blocks convert too; the helper leaves fenced code alone.
    # Math pipes are protected first: conversion strips the delimiters
    # that mark them as content rather than cell separators.
    text = preprocess_latex(_protect_pipes(text))
    rows: list[str] = []
    raw_lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lines: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for raw in raw_lines:
        fm = _fence_match(raw)
        if in_fence:
            lines.append(raw)
            if (
                fm
                and fm.group("marker")[0] == fence_char
                and len(fm.group("marker")) >= fence_len
                and not fm.group("info").strip()
            ):
                in_fence = False
            continue
        if fm:
            in_fence = True
            fence_char = fm.group("marker")[0]
            fence_len = len(fm.group("marker"))
            lines.append(raw)
            continue
        lines.append(_html_breaks(raw))

    links, notes = ({}, {}) if "]:" not in text else _collect_definitions(lines)
    numbers: dict[str, int] = {}
    if links or notes:
        _apply_references(lines, links, notes, numbers)

    i = 0
    n = len(lines)
    paragraph: list[str] = []
    fence_marker: str | None = None
    fence_rows: list[str] = []
    table_rows: list[str] = []

    def flush_paragraph() -> None:
        nonlocal paragraph
        if not paragraph:
            return
        if len(paragraph) == 1 and (image := _standalone_image(paragraph[0])) is not None:
            paragraph = []
            rows.extend(_image_rows(image[0], image[1], cols, images))
            return
        if any(DISPLAY_BREAK in item for item in paragraph):
            # A display grid is emitted verbatim: its rows carry NBSP padding
            # and a hanging indent that ``strip``/reflow would destroy.
            for chunk in "".join(paragraph).split(DISPLAY_BREAK):
                rows.extend(_wrap_fit(_inline(chunk), cols))
            paragraph = []
            return
        joined = " ".join(x.strip() for x in paragraph)
        paragraph = []
        for chunk in joined.split(_BR_LINE):
            chunk = chunk.strip()
            if not chunk:
                if rows and rows[-1] != "":
                    rows.append("")
                continue
            rows.extend(_wrap_fit(_inline(chunk), cols))

    def flush_table() -> None:
        nonlocal table_rows
        if not table_rows:
            return
        segments = _table_segments(table_rows)
        table_rows = []
        for segment in segments:
            sep_line = segment[1] if len(segment) > 1 and _TABLE_SEP_RE.match(segment[1]) else None
            if sep_line is None or len(_split_row(segment[0])) != len(_split_row(sep_line)):
                # Not a GFM table after all (no delimiter row where one
                # belongs, or header/delimiter cell counts disagree):
                # the lines are prose, pipes and all.
                joined = " ".join(r.strip() for r in segment)
                for chunk in joined.split(_BR_LINE):
                    chunk = chunk.strip()
                    if chunk:
                        rows.extend(_wrap_fit(_inline(chunk), cols))
                    elif rows and rows[-1] != "":
                        rows.append("")
                continue
            indent = _table_indent(segment, cols)
            body = [segment[0], *segment[2:]]
            rendered = _render_table(
                [_split_row(r) for r in body], sep_line, max(1, cols - indent), streaming=streaming
            )
            prefix = " " * indent
            rows.extend(prefix + r if r else r for r in rendered)

    #: A bullet deeper than three spaces nests while a list is still open, but
    #: is an indented code block once the list has ended.
    in_list = False

    while i < n:
        line = lines[i]
        i += 1
        list_open = in_list
        in_list = False

        if fence_marker is not None:
            m = _FENCE_RE.match(line)
            if (
                m
                and m.group("marker")[0] == fence_marker[0]
                and len(m.group("marker")) >= len(fence_marker)
                and not m.group("info").strip()
            ):
                fence_marker = None
                rows.extend(_render_code(fence_rows, cols))
                fence_rows = []
                continue
            fence_rows.append(line)
            continue
        if line.strip() == _BR_LINE:
            flush_paragraph()
            if rows and rows[-1] != "":
                rows.append("")
            continue

        stripped = line.strip()
        # Every block-level construct this loop recognises starts with one of
        # these characters once its indentation is skipped. Prose does not,
        # so the eight regexes below are skipped for the common line instead
        # of being tried and missed one after another.
        special = stripped.lstrip("#`~-=*+_>|:<0123456789") != stripped
        is_table_sep = bool(special and stripped and _TABLE_SEP_RE.match(line))
        # A table is broken by the beginning of another block-level
        # structure, even when that line happens to contain a pipe; and
        # it only starts at a header whose delimiter row matches its
        # cell count -- a lone ``|``-prefixed line is prose, not a table.
        starts_block = (
            "|" in line
            and special
            and bool(
                _FENCE_RE.match(line)
                or _HEADING_RE.match(line)
                or _QUOTE_RE.match(line)
                or _BULLET_RE.match(line)
                or _ORDERED_RE.match(line)
            )
        )
        is_table_row = (
            not starts_block
            and "|" in line
            and (
                is_table_sep
                or bool(table_rows)
                or (
                    i < n
                    and _TABLE_SEP_RE.match(lines[i])
                    and len(_split_row(line)) == len(_split_row(lines[i]))
                )
            )
        )
        if is_table_row:
            if is_table_sep and not table_rows:
                # Orphan separator without a header row; render as plain text.
                flush_paragraph()
                rows.extend(_wrap_fit(_inline(stripped), cols))
                continue
            flush_paragraph()
            table_rows.append(line)
            continue
        flush_table()

        m = _fence_match(line)
        if m:
            flush_paragraph()
            fence_marker = m.group("marker")
            lang = m.group("info").strip().split(" ")[0] if m.group("info").strip() else ""
            fence_rows = [f"\x00lang:{lang}"] if lang else []
            continue

        if not stripped:
            flush_paragraph()
            if rows and rows[-1] != "":
                rows.append("")
            continue
        if stripped == _BR_LINE:
            flush_paragraph()
            rows.append("")
            continue

        if not special and not (not paragraph and line.startswith("    ")):
            # Prose: no block marker starts on this line, so none of the
            # regexes below can match it. An indented line is still checked,
            # because four spaces open a code block when no paragraph is open.
            paragraph.append(line)
            continue

        hm = _HEADING_RE.match(line)
        if hm:
            flush_paragraph()
            level = len(hm.group(1))
            body = _inline(hm.group(2).strip())
            if level == 1:
                styled = f"{ansi.BOLD}{ansi.UNDERLINE}{body}{ansi.UNDERLINE_OFF}{ansi.DIM_OFF}"
            else:
                styled = f"{ansi.BOLD}{body}{ansi.DIM_OFF}"
            rows.extend(_wrap_fit(styled, cols))
            continue

        sm = _SETEXT_RE.match(line)
        if sm and paragraph:
            # A paragraph underlined by ``===``/``---`` is a heading.
            level = 1 if sm.group(1).startswith("=") else 2
            joined = " ".join(x.strip() for x in paragraph)
            paragraph = []
            for chunk in joined.split(_BR_LINE):
                chunk = chunk.strip()
                if not chunk:
                    continue
                body = _inline(chunk)
                if level == 1:
                    body = f"{ansi.BOLD}{ansi.UNDERLINE}{body}{ansi.UNDERLINE_OFF}{ansi.DIM_OFF}"
                else:
                    body = f"{ansi.BOLD}{body}{ansi.DIM_OFF}"
                rows.extend(_wrap_fit(body, cols))
            continue

        if _RULE_RE.match(line) or _HR_HTML_RE.match(line.strip()):
            flush_paragraph()
            rows.append(_rule(cols))
            continue

        qm = _QUOTE_RE.match(line)
        if qm:
            flush_paragraph()
            quote_lines = [qm.group(1)]
            while i < n:
                nxt = lines[i]
                if not nxt.strip():
                    break
                if _fence_match(nxt) or _HEADING_RE.match(nxt) or _RULE_RE.match(nxt):
                    break
                if _BULLET_RE.match(nxt) or _ORDERED_RE.match(nxt):
                    break
                qn = _QUOTE_RE.match(nxt)
                if qn:
                    quote_lines.append(qn.group(1))
                    i += 1
                    continue
                # Lazy continuation line.
                quote_lines.append(nxt.strip())
                i += 1
            rows.extend(_quote_block(quote_lines, cols, streaming=streaming, images=images))
            continue

        bm = _BULLET_RE.match(line)

        # Indented four or more, a bullet is code unless it continues a list
        # that is already open -- nested items are indented more than three
        # spaces, and a list deeper than two levels must still nest.
        if bm and (len(bm.group(1)) < 4 or list_open):
            flush_paragraph()
            in_list = True
            indent = min(len(bm.group(1)), 8)
            task = _TASK_RE.match(bm.group(3))
            if task:
                # A task list reads as a checkbox, like vx's `- [x] done`.
                done = task.group(1).lower() == "x"
                mark = "☑" if done else "☐"
                body = _inline(task.group(2))
                rows.extend(_checkbox(indent, mark, body, done, cols))
                continue
            rows.extend(_bullet(indent, _inline(bm.group(3)), cols))
            continue

        om = _ORDERED_RE.match(line)
        if om:
            flush_paragraph()
            in_list = True
            indent = min(len(om.group(1)), 8)
            rows.extend(_ordered(indent, om.group(2), _inline(om.group(3)), cols))
            continue

        if line.startswith("    ") and not paragraph:
            # Indented code block.
            code_rows = [line[4:]]
            while i < n and (lines[i].startswith("    ") or not lines[i].strip()):
                code_rows.append(lines[i][4:] if lines[i].startswith("    ") else "")
                i += 1
            rows.extend(_render_code(code_rows, cols))
            continue

        paragraph.append(line)

    flush_paragraph()
    flush_table()
    if fence_marker is not None:
        rows.extend(_render_code(fence_rows, cols))
    if numbers:
        if rows and rows[-1] != "":
            rows.append("")
        rows.extend(_footnote_rows(_footnote_bodies(notes, numbers, links), numbers, cols))

    while rows and rows[-1] == "":
        rows.pop()
    return rows


from .code import (  # noqa: E402  (render uses _render_code)
    FenceRenderer,
    Grammar,
    Highlighter,
    _render_code,
    code_panel,
    fence_renderers,
    highlight_line,
    languages,
    pygments_highlighter,
    register_fence,
    register_language,
    set_highlighter,
    unregister_fence,
    unregister_language,
)

__all__ = [
    "FenceRenderer",
    "Grammar",
    "Highlighter",
    "ImageRenderer",
    "_render_code",
    "code_panel",
    "fence_renderers",
    "highlight_line",
    "languages",
    "pygments_highlighter",
    "register_fence",
    "register_language",
    "render",
    "set_highlighter",
    "unregister_fence",
    "unregister_language",
]
