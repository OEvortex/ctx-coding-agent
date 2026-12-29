"""Core transcript block primitives and conversation blocks."""

from __future__ import annotations

import re
import sys
import time
from contextlib import suppress
from dataclasses import dataclass, field
from functools import lru_cache

from ctx.code.brand import ITALIC_BRAND
from ctx.code.tui.ext import seam
from ctx.term import ansi, cache, formatting, markdown
from ctx.term import theme as _theme
from ctx.term.markdown import code as _md_code

#: vx's assistant gutter: two columns of breathing room on every reply row.
GUTTER = 2
#: The connected rail that marks a user prompt in the transcript.
USER_RAIL = "┃"
#: Row budget for a `!cmd`'s folded output, mirroring vx's compact transcript.
OUTPUT_PREVIEW_ROWS = 5
#: Rows an option's preview may take while it is the banded choice.
ASK_PREVIEW_ROWS = 3

_NOTICE_GLYPHS = {
    "information": "i",
    "success": "✓",
    "warning": "!",
    "error": "✗",
    "cancelled": "⊘",
    "neutral": "*",
}


_expanded = False


def set_expanded(flag: bool) -> None:
    """ctrl+o unfolds a `!cmd`'s output, vx's full-transcript view."""
    global _expanded
    if flag == _expanded:
        return
    _expanded = flag
    # Every block's rows were built under the old expansion, so the cache has
    # to miss for all of them, not just for the ones that read ``_expanded``.
    cache.bump_generation()


def expanded() -> bool:
    return _expanded


def _gutter(rows: list[str], width: int) -> list[str]:
    lead = " " * GUTTER
    return [lead + r if r else "" for r in rows]


#: Widths whose rows a block keeps between renders. The viewport's own cache
#: holds one width, so this is what makes a resize back to a width the block
#: has already drawn -- alt+t toggling the sidebar, a terminal restored after
#: being maximized -- a dict lookup instead of a re-render.
MEMO_WIDTHS = 3


@dataclass
class Block(cache.Revisioned):
    kind: str = "notice"
    #: Rows already built, per width, with the revision and paint generation
    #: they were built from. Mutated in place so storing rows bumps no revision.
    _width_rows: dict[int, tuple[int, int, tuple[object, ...], list[str]]] = field(
        default_factory=dict, repr=False, compare=False
    )

    def rows(self, width: int) -> list[str]:
        raise NotImplementedError

    def parts(self) -> tuple[cache.Revisioned, ...]:
        """Nested values whose mutations change this block's rows."""
        return ()

    def cacheable(self) -> bool:
        """False for rows that follow a clock rather than the block's fields."""
        return True

    def signature(self) -> tuple:
        """This block's own revision, and its children's, for the row cache."""
        parts = self.parts()
        if not parts:
            return (self._rev,)
        return (self._rev, tuple(part.signature() for part in parts))

    def _recall(self, width: int, *extra: object) -> list[str] | None:
        """Rows built at this width and still current, or ``None``.

        The key is the one the viewport validates with -- the block's revision
        and the paint generation -- plus whatever module state this block's rows
        read besides its fields (``extra``). Caching a width the viewport has
        moved past is what makes a resize oscillating between two widths cost
        nothing on the way back.
        """
        entry = self._width_rows.get(width)
        if entry is None:
            return None
        rev, generation, extra_key, rows = entry
        if rev != self._rev or generation != cache.generation() or extra_key != extra:
            return None
        return rows

    def _remember(self, width: int, rows: list[str], *extra: object) -> list[str]:
        """Keep rows for this width, dropping the oldest width past the budget."""
        if len(self._width_rows) >= MEMO_WIDTHS and width not in self._width_rows:
            self._width_rows.pop(next(iter(self._width_rows)))
        self._width_rows[width] = (self._rev, cache.generation(), extra, rows)
        return rows


@dataclass
class Welcome(Block):
    """vx's welcome line: bright brand, dim build label and hint."""

    version: str = ""
    kind: str = "welcome"

    def rows(self, width: int) -> list[str]:
        t = _theme.current()
        label = f"v{self.version}" if self.version else ""
        rows = ansi.wrap(
            f"{t.subtitle_style}{ITALIC_BRAND}{ansi.RESET}"
            f"{t.dim_style} {label} · Run /help for commands{ansi.RESET}",
            width,
        )
        return rows


@dataclass
class UserTurn(Block):
    """vx's prompt card: a connected rail, bold text, no background."""

    text: str = ""
    #: What the prompt carried besides its words, such as an image chip.
    attachments: str = ""
    kind: str = "user"

    def rows(self, width: int) -> list[str]:
        t = _theme.current()
        window = max(1, width - 2)
        lead = f"{t.user_card_marker_style}{USER_RAIL}{ansi.RESET} {ansi.BOLD}"
        body = ansi.markup(self.text)
        out: list[str] = []
        for logical in body.replace("\r\n", "\n").split("\n"):
            for chunk in ansi.wrap(logical, window) if logical else [""]:
                out.append(f"{lead}{chunk}{ansi.RESET}")
        if self.attachments:
            rail = f"{t.user_card_marker_style}{USER_RAIL}{ansi.RESET}"
            chip = f"{t.dim_style}⧉ {self.attachments}{ansi.RESET}"
            for chunk in ansi.wrap(chip, window) if window else [chip]:
                out.append(f"{rail} {chunk}")
        return out or [f"{lead}{ansi.RESET}"]


_FENCE_LINE_RE = re.compile(r"(?m)^ {0,3}(`{3,}|~{3,})([^\n]*)$")
_FENCE_HEAD_RE = re.compile(r"^ {0,3}(?P<marker>`{3,}|~{3,})(?P<info>.*)$")
#: Lines that begin an independently rendered top-level markdown block.
_BLOCK_LINE_RE = re.compile(r"^ {0,3}(?:#{1,6}[ \t]|[-*+\u2022][ \t]|\d{1,3}[.)][ \t])")


#: The scanner's committed state before any text: no open fence or math, and
#: no previous line to be indented code.
_CLEAN_SCAN = (None, 0, 0, 0, 0, "")


def _open_fence_offset(text: str) -> int | None:
    """Where a top-level fence still open at the end of ``text`` begins."""
    marker: str | None = None
    start = 0
    pos = 0
    for line in text.split("\n"):
        match = _FENCE_HEAD_RE.match(line)
        if marker is None:
            if match:
                marker = match.group("marker")
                start = pos
        elif (
            match
            and match.group("marker")[0] == marker[0]
            and len(match.group("marker")) >= len(marker)
            and not match.group("info").strip()
        ):
            marker = None
        pos += len(line) + 1
    return start if marker is not None else None


def _scan_boundary(text: str, pos: int, state: tuple, best: int) -> tuple[int, int, tuple]:
    """Advance the settled-boundary scan over complete lines from ``pos``.

    Returns the last safe boundary, the start of the unfinished final line,
    and the construct state there. An unfinished line is not scanned: its
    fence or math tokens are not final until its newline arrives. Each line is
    scanned once as it completes, so a long streamed block costs O(new text).
    """
    marker, dollars, parens, brackets, begins, previous = state
    end = len(text)
    while True:
        newline = text.find("\n", pos, end)
        if newline == -1:
            break
        line = text[pos:newline]
        if not line:
            if (
                marker is None
                and not dollars % 2
                and not parens
                and not brackets
                and not begins
                and not previous.startswith("    ")
            ):
                stop = newline + 1
                while stop < end and text[stop] == "\n":
                    stop += 1
                best = stop
                pos = stop
                continue
        else:
            match = _FENCE_LINE_RE.match(line)
            if match is not None:
                fence = match.group(1)
                if marker is None:
                    marker = fence
                elif (
                    fence[0] == marker[0]
                    and len(fence) >= len(marker)
                    and not match.group(2).strip()
                ):
                    marker = None
            # Display math and TeX environments can span blank lines.
            dollars += line.count("$$")
            parens += line.count("\\(") - line.count("\\)")
            brackets += line.count("\\[") - line.count("\\]")
            begins += line.count("\\begin{") - line.count("\\end{")
            previous = line
        pos = newline + 1
    return best, pos, (marker, dollars, parens, brackets, begins, previous)


def _settled_boundary(text: str, start: int = 0) -> int:
    """Offset just past the last blank-line run where *text* splits cleanly.

    The prefix before the offset renders exactly as it will in the finished
    reply -- no fence, display math, or environment is open across it -- so a
    streaming block can cache its rows and re-render only the tail that is
    still arriving, instead of re-rendering the whole reply at 60 fps. A
    blank line ends a paragraph, table, or quote in the renderer, which is
    what makes the split safe; the checks reject the constructs that can
    span one.
    """
    best, _pos, _state = _scan_boundary(text, start, _CLEAN_SCAN, start)
    return best


class _StreamingMarkdown:
    """Incremental markdown layout for text that grows at its end.

    Shared by the streaming assistant reply and the compaction card: finished
    paragraphs (and the complete lines of an open fence or a run of list
    items) are laid out once and kept, so each frame paints only what
    arrived since the last one.
    """

    def __init__(self) -> None:
        self._settled_text: str | None = None
        self._settled_end = 0
        self._settled_width = 0
        self._settled_gen = -1
        self._settled_rows: list[str] = []
        self._fence_cache: tuple | None = None
        self._fence_scan: tuple | None = None
        self._boundary_scan: tuple | None = None
        self._line_chunks: tuple | None = None

    def rows(self, text: str, body_width: int, suffix: str = "") -> list[str]:
        """Settled prefix from the cache, still-arriving tail rendered fresh.

        Re-rendering the whole reply on every frame made each frame cost
        O(reply) -- and the loop stalls, tokens back up, and the next frame
        costs more: the transcript froze for hundreds of milliseconds at a
        stretch in the middle of long replies while the SDK streamed on.
        When the settled prefix grows, only the newly settled chunk renders
        and its rows append to the cached ones, so each character is
        rendered once as part of the prefix, not once per paragraph.

        The boundary search starts where it settled last frame, so the scan
        covers the text that arrived since rather than the whole reply.
        """
        generation = cache.generation()
        settled_text = self._settled_text
        settled_end = self._settled_end
        reusable = (
            settled_text is not None
            and body_width == self._settled_width
            and generation == self._settled_gen
            and settled_end <= len(text)
            and text.startswith(settled_text)
        )
        scan = self._boundary_scan
        if scan is not None and text.startswith(scan[1]):
            scan_pos, prefix, best, scan_state = scan
            old_pos = scan_pos
            boundary, scan_pos, scan_state = _scan_boundary(text, scan_pos, scan_state, best)
            if scan_pos != old_pos:
                prefix = text[:scan_pos]
        else:
            boundary, scan_pos, scan_state = _scan_boundary(text, 0, _CLEAN_SCAN, 0)
            prefix = text[:scan_pos]
        object.__setattr__(self, "_boundary_scan", (scan_pos, prefix, boundary, scan_state))
        full = text + suffix if suffix else text
        if boundary <= 0:
            return self._tail_rows(full, 0, body_width)
        settled = self._settled_rows if reusable else []
        # Cache bookkeeping, not content: bypass the revision bump when
        # storing, or the viewport's captured signature never matches again
        # and the block re-renders every frame anyway.
        if not reusable or boundary < settled_end:
            settled = markdown.render(text[:boundary], body_width)
            self._store_settled(text, boundary, body_width, generation, settled)
        elif boundary > settled_end:
            chunk = markdown.render(text[settled_end:boundary], body_width)
            if chunk:
                settled = [*settled, "", *chunk] if settled else chunk
            self._store_settled(text, boundary, body_width, generation, settled)
        tail = self._tail_rows(full, boundary, body_width)
        if settled and tail:
            return [*settled, "", *tail]
        return settled + tail

    def _tail_rows(self, text: str, boundary: int, body_width: int) -> list[str]:
        """Rows for the still-arriving tail, incrementally by block.

        A reply that streams a long code block never reaches a blank-line
        boundary inside the fence, so re-rendering the whole tail every frame
        cost O(block) per token and the frame time grew with the answer. The
        fence's complete lines are laid out once and kept, and a streamed list
        or run of headings is laid out item by item for the same reason: only
        the piece still arriving is painted again.
        """
        tail = text[boundary:]
        if not tail:
            return []
        if "```" in tail or "~~~" in tail:
            cached = self._fence_scan
            if (
                cached is not None
                and tail.startswith(cached[0])
                and tail[len(cached[0]) :].startswith(cached[2])
            ):
                fence_at = cached[1]
            else:
                fence_at = _open_fence_offset(tail)
                if fence_at is None:
                    object.__setattr__(self, "_fence_scan", None)
                else:
                    opener = tail[fence_at:].split("\n", 1)[0]
                    object.__setattr__(self, "_fence_scan", (tail[:fence_at], fence_at, opener))
            if fence_at is not None:
                fence_rows = self._open_fence_rows(tail[fence_at:], body_width)
                if fence_rows is not None:
                    head = tail[:fence_at]
                    if not head.strip():
                        return fence_rows
                    head_rows = markdown.render(head, body_width, streaming=True)
                    blank = head.rstrip(" \t").endswith("\n\n")
                    return [*head_rows, *([""] if blank else []), *fence_rows]
                object.__setattr__(self, "_fence_scan", None)
        chunked = self._line_chunk_rows(text, boundary, body_width, tail)
        if chunked is not None:
            return chunked
        return markdown.render(tail, body_width, streaming=True)

    def _line_chunk_rows(
        self, text: str, boundary: int, body_width: int, tail: str
    ) -> list[str] | None:
        """Rows for a streamed run of independent line blocks, cached per line.

        Top-level list items, headings and ordered items each render on their
        own, so a streamed list lays out only the item still arriving while the
        finished items stay cached. Constructs whose layout spans lines -- a
        fence, display math, a table or reference definitions -- fall back to a
        whole-tail render.
        """
        if "```" in tail or "~~~" in tail or "$$" in tail or "\\(" in tail or "]:" in tail:
            return None
        generation = cache.generation()
        cached = self._line_chunks
        prefix: str | None = None
        if (
            cached is not None
            and cached[0] == boundary
            and cached[1] == body_width
            and cached[2] == generation
            and cached[4] <= len(text)
            and text.startswith(cached[3])
        ):
            chunk_start, rows, pos = cached[5], list(cached[6]), cached[4]
            prefix = cached[3]
            old_pos = pos
        else:
            chunk_start, rows, pos = boundary, [], boundary
            old_pos = -1
        end = len(text)
        split = False
        while True:
            newline = text.find("\n", pos, end)
            if newline == -1:
                break
            line = text[pos:newline]
            if pos > chunk_start and _BLOCK_LINE_RE.match(line):
                rows.extend(markdown.render(text[chunk_start:pos], body_width))
                chunk_start = pos
                split = True
            pos = newline + 1
        if prefix is None or pos != old_pos:
            prefix = text[:pos]
        object.__setattr__(
            self,
            "_line_chunks",
            (boundary, body_width, generation, prefix, pos, chunk_start, tuple(rows)),
        )
        if not split and not rows:
            return None
        return [*rows, *markdown.render(text[chunk_start:], body_width, streaming=True)]

    def _open_fence_rows(self, fence_text: str, cols: int) -> list[str] | None:
        """Rows for a fence still open at the end of ``fence_text``, or None.

        Mirrors ``markdown.code.code_panel`` over the lines that have arrived:
        complete lines are laid out once and memoized on the block, and only
        the partial last line is re-painted per frame.
        """
        if "\r" in fence_text:
            return None
        first, newline, rest = fence_text.partition("\n")
        match = _FENCE_HEAD_RE.match(first)
        if match is None:
            return None
        info = match.group("info")
        marker = match.group("marker")
        language = info.strip().split(" ")[0] if info.strip() else ""
        lowered = language.strip().lower()
        if lowered and lowered in markdown.fence_renderers():
            return None
        body_lines = rest.split("\n") if newline else [""]
        complete = body_lines[:-1] if newline else []
        partial = body_lines[-1]

        def closes(line: str) -> bool:
            m = _FENCE_HEAD_RE.match(line)
            return bool(
                m
                and m.group("marker")[0] == marker[0]
                and len(m.group("marker")) >= len(marker)
                and not m.group("info").strip()
            )

        if closes(partial):
            return None
        theme = _theme.current()
        version = _md_code._version
        generation = cache.generation()
        memo = _md_code._panel_memo(language, theme, cols, version)
        grammar = _md_code._GRAMMARS.get(lowered) if language else None
        cached = self._fence_cache
        rows: list[str]
        state: int
        max_code: int
        done: int
        complete_prefix = ""
        if (
            cached is not None
            and cached[0] == cols
            and cached[1] == generation
            and cached[2] == version
            and cached[3] == language
            and cached[4] == first
            and rest.startswith(cached[5])
            and len(complete) >= cached[6]
        ):
            _, _, _, _, _, complete_prefix, done, rows, state, max_code = cached
            rows = list(rows)
        else:
            done = 0
            rows = []
            state = _md_code._BLOCK_NONE
            max_code = 0
        for line in complete[done:]:
            if closes(line):
                return None
            line_rows, line_width = _md_code._panel_line(line, language, theme, cols, memo, state)
            rows.extend(line_rows)
            if line_width > max_code:
                max_code = line_width
            state = _md_code._block_state(line, grammar, state)
        done = len(complete)
        partial_rows, partial_width = _md_code._panel_line(
            partial, language, theme, cols, memo, state
        )
        label_width = min(ansi.width(language), max(0, cols - 4)) if language else 0
        panel = min(cols, max(6, max_code, partial_width, label_width + 4))
        if not complete_prefix or done != len(complete):
            complete_prefix = rest[: len(rest) - len(partial) - (1 if newline else 0)]
        object.__setattr__(
            self,
            "_fence_cache",
            (
                cols,
                generation,
                version,
                language,
                first,
                complete_prefix,
                done,
                tuple(rows),
                state,
                max_code,
            ),
        )
        return [
            _md_code._panel_header(language, panel),
            *rows,
            *partial_rows,
            f"{ansi.dim()}{ansi.repeat('─', panel)}{ansi.RESET}",
        ]

    def _store_settled(
        self, text: str, boundary: int, body_width: int, generation: int, rows: list[str]
    ) -> None:
        object.__setattr__(self, "_settled_text", text[:boundary])
        object.__setattr__(self, "_settled_end", boundary)
        object.__setattr__(self, "_settled_width", body_width)
        object.__setattr__(self, "_settled_gen", generation)
        object.__setattr__(self, "_settled_rows", rows)


@dataclass
class Assistant(Block):
    """Streaming markdown reply, indented by vx's two-column gutter."""

    text: str = ""
    kind: str = "assistant"
    #: Live blocks render incrementally (settled prefix cached, tail fresh);
    #: a finished block always renders whole, so its rows are exact.
    streaming: bool = False
    #: Incremental layout state for the live stream: settled prefix rows,
    #: open-fence lines and complete list items, so each frame paints only
    #: what arrived since the last one.
    _stream: _StreamingMarkdown = field(
        default_factory=_StreamingMarkdown, repr=False, compare=False
    )
    #: Focused genui program inside this reply (-1 when the block is not focused).
    genui_program: int = -1
    _genui_sources: list[str] = field(default_factory=list, repr=False, compare=False)
    _genui_uis: list = field(default_factory=list, repr=False, compare=False)
    _genui_spans: list[tuple[int, int]] = field(default_factory=list, repr=False, compare=False)
    #: The text the segment split was taken from, and that split, so a render
    #: of unchanged text never rescans the reply.
    _genui_text: str | None = field(default=None, repr=False, compare=False)
    _genui_segments: list[tuple[str, str, bool]] = field(
        default_factory=list, repr=False, compare=False
    )

    def _sync_genui(self) -> list[tuple[str, str, bool]]:
        """Split the reply into prose and genui programs, reusing ``GenUI``.

        The split is a scan of the whole reply, and this runs on every render
        of a reply that contains a fence -- so it is remembered against the
        text object it was taken from. Strings are immutable, so the same
        object is the same text.
        """
        from ctx.term import genui as _genui

        if self._genui_text is not self.text:
            segments = _genui.extract_segments(self.text)
            object.__setattr__(self, "_genui_text", self.text)
            object.__setattr__(
                self, "_genui_segments", [(s.kind, s.text, s.closed) for s in segments]
            )
            sources = [segment.text for segment in segments if segment.kind == "genui"]
            if sources != self._genui_sources:
                uis = []
                for segment in segments:
                    if segment.kind == "genui":
                        uis.append(_genui.GenUI(segment.text))
                object.__setattr__(self, "_genui_sources", sources)
                object.__setattr__(self, "_genui_uis", uis)
        return self._genui_segments

    def genui_units(self) -> list:
        """The ``GenUI`` objects for this reply's fenced genui programs."""
        self._sync_genui()
        return list(self._genui_uis)

    def set_genui_program(self, index: int) -> None:
        self.genui_program = index

    def genui_changed(self) -> None:
        """Bump the row-cache revision after a genui widget changed its state."""
        object.__setattr__(self, "_rev", self.__dict__.get("_rev", 0) + 1)

    def _genui_rows(self, body_width: int) -> list[str]:
        from ctx.term import genui as _genui

        segments = self._sync_genui()
        if not any(kind == "genui" for kind, _text, _closed in segments):
            return markdown.render(self.text, body_width)
        uis = self._genui_uis
        out: list[str] = []
        spans: list[tuple[int, int]] = []
        genui_index = 0
        for kind, text, closed in segments:
            if kind == "text":
                body = text.strip("\n")
                if not body:
                    continue
                chunk = markdown.render(body, body_width)
                if out and chunk:
                    out.append("")
                out.extend(chunk)
                continue
            if genui_index >= len(uis):
                continue
            ui = uis[genui_index]
            interactive = self.genui_program == genui_index
            rows = ui.render(body_width, streaming=not closed, interactive=interactive)
            if out and rows:
                out.append("")
            start = len(out)
            out.extend(rows)
            spans.append((start, len(rows)))
            genui_index += 1
        object.__setattr__(self, "_genui_spans", spans)
        _ = _genui
        return out

    def rows(self, width: int) -> list[str]:
        memo = self._recall(width)
        if memo is not None:
            return memo
        body_width = max(1, width - GUTTER)
        if self.streaming:
            rendered = self._stream.rows(self.text, body_width)
        elif "```" in self.text:
            rendered = self._genui_rows(body_width)
        else:
            rendered = markdown.render(self.text, body_width)
        if not rendered:
            return []
        return self._remember(width, _gutter(rendered, width))


@lru_cache(maxsize=8192)
def _strip_thought(line: str) -> str:
    """ctx's collapsed-thinking flattening, memoized per finished line."""
    with suppress(Exception):
        # ctx flattens the markup in folded thinking, so vx shows the
        # same words it does instead of raw ``**emphasis**``.
        from ctx.term.formatting import plain_line

        return plain_line(line)
    return line


def thinking_line_budget() -> int | None:
    """How many rows a finished thought keeps, from ctx's ``ui.thinking_lines``.

    The budget counts *rendered* rows, not source lines: providers stream one
    paragraph, so a line-based budget kept the whole thought and never folded
    anything. ``"none"`` shows everything, a digit caps the rows and leaves a
    ``... (N more rows)`` tail.
    """
    from ctx.core.config import config

    return _budget_of(str(config.ui.thinking_lines))


@lru_cache(maxsize=8)
def _budget_of(setting: str) -> int | None:
    if setting == "none":
        return None
    try:
        return max(1, int(setting))
    except ValueError:
        return 2


@dataclass
class Thinking(Block):
    """Reasoning, drawn as a one-call group: ``● Thinking · 4.0s`` and its rows.

    Live, the thought streams under a ``│`` spine at full length. Once it ends
    it keeps ``ui.thinking_lines`` rendered rows under ``├`` and closes with
    ``└ ... (N more rows)``, so a finished turn has a predictable height and
    says how much it is not showing. A resumed session arrives already folded.
    """

    text: str = ""
    streaming: bool = True
    elapsed: float | None = None
    kind: str = "thinking"

    def _rows(self, width: int) -> list[str]:
        body_width = max(1, width - 4)
        out: list[str] = []
        for line in self.text.strip().split("\n"):
            line = line.strip()
            if not line:
                continue
            out.extend(ansi.wrap_cached(_strip_thought(line), body_width))
        return out

    def rows(self, width: int) -> list[str]:
        budget = sys.modules[__package__ or "ctx.code.tui.blocks"].thinking_line_budget()
        memo = self._recall(width, budget)
        if memo is not None:
            return memo
        t = _theme.current()
        head = f"{t.dim_style}● Thinking{ansi.RESET}"
        if self.elapsed is not None and not self.streaming:
            head += f"{t.dim_style} · {formatting.duration(self.elapsed)}{ansi.RESET}"
        # A pane narrower than the header itself used to draw it past the edge
        # and wrap the frame under the composer.
        head = ansi.clip(head, width)
        body = self._rows(width)
        if not body:
            return self._remember(width, [head], budget)

        if self.streaming:
            return self._remember(
                width,
                [head]
                + [f"{t.dim_style}│{ansi.RESET} {t.dim_style}{row}{ansi.RESET}" for row in body],
                budget,
            )

        shown = body if budget is None else body[:budget]
        hidden = len(body) - len(shown)
        out = [head]
        for index, row in enumerate(shown):
            # ``├`` while another row follows (or the tail will), ``└`` last.
            mark = "├" if hidden or index < len(shown) - 1 else "└"
            out.append(f"{t.dim_style}{mark}{ansi.RESET} {t.dim_style}{row}{ansi.RESET}")
        if hidden:
            noun = "row" if hidden == 1 else "rows"
            out.append(
                ansi.ellipsis(f"{t.dim_style}└ ... ({hidden} more {noun}){ansi.RESET}", width)
            )
        return self._remember(width, out, budget)


@dataclass
class HistoryFold(Block):
    """What a scrollback limit dropped: one row where the old transcript was.

    tmux grows a pane's history silently; a transcript that loses its own head
    should say so, or an old turn simply disappears with no trace.
    """

    dropped: int = 0
    kind: str = "notice"

    def rows(self, width: int) -> list[str]:
        t = _theme.current()
        label = f"↑ {self.dropped:,} earlier rows dropped · /settings → history"
        return [f"  {t.dim_style}{ansi.ellipsis(label, max(1, width - 2))}{ansi.RESET}"]


@dataclass
class Notice(Block):
    """A gutter rule, a tone glyph, the body, and a foldable detail chip.

    ``│ !  retrying 2/3 in 4s — rate limited        ▸ detail``

    The rule aligns a notice with the transcript's other gutters; the chip says
    there is more (a log tail, an error body) folded behind ``ctrl+o``.
    """

    topic: str = ""
    body: str = ""
    detail: str = ""
    tone: str = "information"
    kind: str = "notice"

    def rows(self, width: int) -> list[str]:
        t = _theme.current()
        label_style = {
            "warning": t.warning_style,
            "error": t.red_style,
            "success": t.green_style,
            "cancelled": t.dim_style,
        }.get(self.tone, t.system_notice_label_style)
        glyph = _NOTICE_GLYPHS.get(self.tone, "*")
        gutter = f"{t.dim_style}│{ansi.RESET} "
        topic = f"{t.dim_style}{self.topic}:{ansi.RESET} " if self.topic else ""
        body = ansi.markup(self.body) if self.body else ""
        line = (
            f"{gutter}{label_style}{glyph}{ansi.RESET}  {topic}"
            f"{t.system_notice_text_style}{body}{ansi.RESET}"
        )
        # Wrap the body first; the chip is padded onto the last line after, so
        # the wrapper cannot collapse its alignment spaces.
        out = ansi.wrap(line, width)
        detail = self.detail.strip()
        if detail and out:
            chip = "\u25be detail" if _expanded else "\u25b8 detail"
            chip_w = ansi.width(chip)
            room = width - ansi.width(out[-1]) - chip_w - 1
            if room >= 1:
                out[-1] = f"{out[-1]}{' ' * room}{t.dim_style}{chip}{ansi.RESET}"
            elif width >= chip_w:
                out.append(f"{t.dim_style}{chip.rjust(width)}{ansi.RESET}")
        if detail and _expanded:
            # The body starts a gutter-plus-glyph in; the detail hangs under it.
            for source in detail.split("\n"):
                for chunk in ansi.wrap(source, max(1, width - 5)):
                    out.append(f"{t.dim_style}│    {chunk}{ansi.RESET}")
        return out


@dataclass
class ShellRun(Block):
    """A ``!cmd`` the user ran directly, echoed like vx echoes it."""

    command: str = ""
    output: str = ""
    done: bool = False
    success: bool = True
    send_to_llm: bool = False
    kind: str = "tool"

    def rows(self, width: int) -> list[str]:
        t = _theme.current()
        prefix = "!!" if self.send_to_llm else "!"
        # The echo is one row by contract: a command longer than the terminal
        # must elide, never wrap the frame under the composer.
        echo = ansi.ellipsis(self.command, max(1, width - ansi.width(prefix) - 1))
        out = [f"{t.dim_style}{prefix}{ansi.RESET} {ansi.BOLD}{echo}{ansi.RESET}"]
        if not self.done:
            return out
        lines = [ln for ln in self.output.replace("\r", "").split("\n") if ln.strip()]
        if _expanded:
            # Expanded: all lines with 4-space indent, no rail (matching vx)
            for line in lines:
                body = ansi.clip(line, max(1, width - 4))
                out.append(f"    {t.tool_stdout_style}{body}{ansi.RESET}")
        else:
            # Compact: up to OUTPUT_PREVIEW_ROWS with │ prefix, then fold hint
            shown = lines[:OUTPUT_PREVIEW_ROWS]
            for line in shown:
                body = ansi.clip(line, max(1, width - 2))
                out.append(f"{t.tool_stdout_style}│ {body}{ansi.RESET}")
            hidden = len(lines) - len(shown)
            if hidden > 0:
                noun = "line" if hidden == 1 else "lines"
                fold = f"│ … {hidden} {noun} more (ctrl+o to view)"
                out.append(f"{t.dim_style}{ansi.clip(fold, width)}{ansi.RESET}")
        if not self.success:
            suffix = "    exit failure" if _expanded else "│ exit failure"
            out.append(f"{t.dim_style}{suffix}{ansi.RESET}")
        return out


#: Heat levels, from a quiet day to the busiest, as vx's contribution grid draws
#: them: density rather than colour carries the intensity, so any palette works.
HEAT_GLYPHS = ("░", "▒", "▓", "█")
#: Weekday initials, Sunday first to match the columns the grid starts on.
DAY_INITIALS = ("s", "m", "t", "w", "t", "f", "s")
#: Rows that carry a weekday label: Monday, Wednesday and Friday.
DAY_LABELLED = (1, 3, 5)


@dataclass
class Sections(Block):
    """A titled report: sections of ``label / detail`` rows, as vx prints them."""

    title: str = ""
    sections: list[tuple[str, list[tuple[str, str]]]] = field(default_factory=list)
    detail: str = ""
    kind: str = "notice"

    def rows(self, width: int) -> list[str]:
        t = _theme.current()
        out: list[str] = []
        if self.title:
            out.append(
                f"{t.system_notice_label_style}"
                f"{ansi.ellipsis(self.title, max(1, width - 2))}{ansi.RESET}"
            )
        for name, rows in self.sections:
            if out:
                out.append("")
            out.append(f"{t.dim_style}  {ansi.ellipsis(name, max(1, width - 2))}{ansi.RESET}")
            label_width = max((ansi.width(label) for label, _ in rows), default=0)
            label_col = min(label_width + 2, max(12, width // 2))
            for label, row_detail in rows:
                row = f"    {ansi.ellipsis(label, max(1, label_col - 2))}"
                if row_detail:
                    row = ansi.pad(row, 4 + label_col)
                    row += (
                        f"{t.dim_style}"
                        f"{ansi.ellipsis(row_detail, max(1, width - 4 - label_col))}"
                        f"{ansi.RESET}"
                    )
                out.append(row)
        if self.detail:
            if out:
                out.append("")
            out.append(
                f"{t.dim_style}  {ansi.ellipsis(self.detail, max(1, width - 2))}{ansi.RESET}"
            )
        return out


@dataclass
class AskChoice:
    """One offered answer: the label, a line saying what it means, a preview."""

    label: str = ""
    description: str = ""
    preview: str = ""


@dataclass
class AskItem(cache.Revisioned):
    """One question of an ``ask_user`` call with the answer it got (if any)."""

    question: str = ""
    options: list[AskChoice] = field(default_factory=list)
    answer: str | None = None
    custom: bool = False
    multi: bool = False
    checked: list[int] = field(default_factory=list)

    def signature(self) -> tuple:
        # ``checked`` is toggled in place as the reader picks answers, so the
        # revision alone would miss it; the values make the change visible.
        return (self._rev, tuple(self.checked), len(self.options))


@dataclass
class AskUser(Block):
    """The ``ask_user`` tool: questions the model cannot answer by itself.

    It is a tool row like any other, so the question stays welded to the turn
    that asked it instead of floating over the composer. A call may carry
    several questions: answered ones fold to ``✓ question → answer``, the open
    one shows its choices under the selection band, and the ones still to come
    wait as dim lines — the whole request is visible before it is answered.
    """

    items: list[AskItem] = field(default_factory=list)
    at: int = 0
    selected: int = 0
    draft: str = ""
    skipped: bool = False
    started: float | None = None
    ended: float | None = None
    kind: str = "tool"

    @property
    def waiting(self) -> bool:
        return not self.skipped and self.at < len(self.items)

    def parts(self) -> tuple[cache.Revisioned, ...]:
        return tuple(self.items)

    def cacheable(self) -> bool:
        # Finished or still waiting draws a fixed clock; a cancelled call that
        # never reported an end keeps counting, so it must not be frozen.
        return self.waiting or self.ended is not None or self.started is None

    def current(self) -> AskItem | None:
        return self.items[self.at] if 0 <= self.at < len(self.items) else None

    def elapsed(self) -> float | None:
        if self.started is None:
            return None
        return (self.ended if self.ended is not None else time.monotonic()) - self.started

    def rows(self, width: int) -> list[str]:
        t = _theme.current()
        total = len(self.items)
        asked = f"Asked you {total} questions" if total > 1 else "Asked you a question"
        head = f"{ansi.BOLD}{asked}{ansi.RESET}"
        progress = (
            f"{t.dim_style} · {min(self.at + 1, total)}/{total}{ansi.RESET}" if total > 1 else ""
        )
        seconds = self.elapsed()
        clock = (
            f" · {formatting.duration(seconds)}"
            if seconds is not None and not self.waiting
            else ""
        )
        if self.skipped:
            tail = f"{clock} {t.red_style}✗{ansi.RESET}"
        elif self.waiting:
            tail = f"{t.dim_style} · waiting{ansi.RESET}{progress}"
        else:
            tail = f"{clock} {t.green_style}✓{ansi.RESET}"
        glyph = f"{t.dim_style}●{ansi.RESET}" if self.waiting else "●"
        out = [ansi.clip(f"{glyph} {head}{tail}", width)]
        for item in self.items[: self.at]:
            out.extend(self._answered_rows(item, width))
        current = self.current()
        if current is not None and not self.skipped:
            for line in ansi.wrap(" ".join(current.question.split()), max(8, width - 4)):
                out.append(f"{t.dim_style}├{ansi.RESET} {t.hint_style}{line}{ansi.RESET}")
            # One digit, two spaces, the longest label, and a cell of slack.
            longest = max((len(choice.label) for choice in current.options), default=8)
            band = min(longest + 4, max(8, width - 6))
            detail_room = max(0, width - band - 8)
            for index, choice in enumerate(current.options):
                detail = ansi.ellipsis(choice.description, detail_room)
                tail_rows = f"  {t.dim_style}{detail}{ansi.RESET}" if detail else ""
                mark = ""
                if current.multi:
                    mark = "[x] " if index in current.checked else "[ ] "
                text = f"{index + 1}  {mark}{choice.label}"
                if index == self.selected:
                    cell = ansi.pad(text, band + len(mark))
                    out.append(
                        f"{t.dim_style}├{ansi.RESET} {t.selected_completion_style}"
                        f"{cell}{ansi.RESET}{tail_rows}"
                    )
                else:
                    # Padded like the banded row, so every description starts
                    # in the same column.
                    label = ansi.ellipsis(choice.label, max(4, band - 3))
                    cell = ansi.pad(f"{index + 1}  {mark}{label}", band + len(mark))
                    out.append(
                        f"{t.dim_style}├{ansi.RESET} {t.dim_style}{cell}{ansi.RESET}{tail_rows}"
                    )
                # Only the banded choice spends rows on its preview.
                if index == self.selected and choice.preview:
                    out.extend(self._preview_rows(choice.preview, width))
        # Everything after the open question is still to come.
        for item in self.items[self.at + 1 :] if not self.skipped else []:
            pending = ansi.ellipsis(item.question, max(8, width - 6))
            out.append(f"{t.dim_style}├ · {pending}{ansi.RESET}")
        if self.waiting:
            draft = " ".join(self.draft.split())
            if draft:
                typed = ansi.ellipsis(draft, max(4, width - 8))
                out.append(
                    f"{t.dim_style}├{ansi.RESET} {t.selected_completion_style}{typed}{ansi.RESET}"
                )
            count = len(current.options) if current is not None else 0
            if current is not None and current.multi and count:
                hint = f"1-{count} toggles · enter confirms · esc skips"
            elif not count:
                hint = "enter sends your text · esc skips"
            else:
                hint = _ask_hint(count)
            out.append(f"{t.dim_style}└ {ansi.ellipsis(hint, max(4, width - 2))}{ansi.RESET}")
            return [ansi.clip(row, width) if row else "" for row in out]
        if self.skipped:
            answered = sum(1 for item in self.items if item.answer)
            left = total - answered
            body = (
                "skipped" if not answered else f"{answered} of {total} answered · skipped {left}"
            )
            out.append(f"{t.dim_style}└ {body}{ansi.RESET}")
        elif total > 1:
            out.append(f"{t.dim_style}└ all {total} answered{ansi.RESET}")
        return [ansi.clip(row, width) if row else "" for row in out]

    def _preview_rows(self, preview: str, width: int) -> list[str]:
        """A selected option's markdown, a few dim lines, never unbounded."""
        t = _theme.current()
        body = [line for line in preview.strip().splitlines() if line.strip()]
        rows: list[str] = []
        for line in body:
            for wrapped in ansi.wrap(line.rstrip(), max(8, width - 6)):
                rows.append(f"{t.dim_style}│   {wrapped}{ansi.RESET}")
                if len(rows) >= ASK_PREVIEW_ROWS:
                    return rows
        return rows

    def _answered_rows(self, item: AskItem, width: int) -> list[str]:
        t = _theme.current()
        if not item.answer:
            skipped = ansi.ellipsis(item.question, max(8, width - 6))
            return [f"{t.dim_style}├ ✗ {skipped}{ansi.RESET}"]
        # Only a ticked multi-select question reports its ticks: answering by
        # typing on the same question is a plain answer.
        if item.multi and item.checked:
            names = ", ".join(
                item.options[index].label for index in item.checked if index < len(item.options)
            )
            head = ansi.ellipsis(item.question, max(8, width // 2))
            tail = ansi.ellipsis(names or "none", max(8, width - ansi.width(head) - 8))
            line = (
                f"{t.dim_style}├{ansi.RESET} {t.green_style}✓{ansi.RESET} "
                f"{t.dim_style}{head}{ansi.RESET}  {t.dim_style}→{ansi.RESET}  "
                f"{t.hint_style}{tail}{ansi.RESET}"
            )
            return [ansi.clip(line, width)]
        room = max(10, width - 6)
        head = ansi.ellipsis(item.question, max(8, room // 2))
        tail = ansi.ellipsis(item.answer, max(8, room - ansi.width(head) - 4))
        line = (
            f"{t.dim_style}├{ansi.RESET} {t.green_style}✓{ansi.RESET} "
            f"{t.dim_style}{head}{ansi.RESET}  {t.dim_style}→{ansi.RESET}  "
            f"{t.hint_style}{tail}{ansi.RESET}"
        )
        return [ansi.clip(line, width)]


def _ask_hint(count: int) -> str:
    return f"1-{count} or ↑↓ · type an answer · enter sends · esc skips"


def _short(text: str, limit: int = 70) -> str:
    """``text`` on one row, cut to ``limit`` cells without breaking a word."""
    return formatting.truncate_words(" ".join(str(text).split()), limit)


@seam("blocks.spacing")
def spacing(previous: str | None, kind: str) -> int:
    """Blank rows vx leaves between two transcript blocks.

    Every block is its own thought, so each one gets a row of air above it —
    including a tool group, which would otherwise sit welded to the reply that
    introduced it and to the group that followed it. A patch's diff is the one
    exception: it is the other half of the row above it, not a new thought.
    """
    if previous is None:
        return 0
    if kind == "diff":
        return 0
    return 1
