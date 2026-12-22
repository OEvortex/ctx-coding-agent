"""Diff rendering: unified, card and split rows for a terminal transcript.

The library half of what ``ctx.code.tui.blocks.diff`` grew by hand: two texts
(or a unified patch) become rows with a line-number gutter, ``-``/``+``
markers, ``↪`` continuation rows for wrapped lines and folded runs. The
alignment is this module's own (see :func:`_diff_lines`) and reproduces the
shape stdlib :mod:`difflib` picked for the same two files; every row is
cell-accurate through :mod:`ctx.term.ansi`, so a CJK glyph or an emoji never
splits and no row is wider than the ``cols`` it was given.

Three styles, chosen with ``style=``:

``unified``
    One column, ``-``/``+`` gutter. The shape the transcript paints today.
``card``
    The same rows inside a rounded box, one box per file.
``split``
    Old and new side by side, with a divider between the columns.

Nothing here imports the agent or an application: pass ``styles=`` to swap
palette slots for a host's own.
"""

from __future__ import annotations

import os
import re
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace

from ctx.term import ansi, theme

__all__ = [
    "ADDED_TINT",
    "DEFAULT_CONTEXT",
    "REMOVED_TINT",
    "STYLES",
    "render",
    "render_patch",
    "render_rows",
]

#: The shapes ``style=`` accepts: three that lay the rows out on their own,
#: and two variants of ``unified`` that mark a row with a tint or a bar.
STYLES: tuple[str, ...] = ("unified", "card", "split", "soft", "bar")

#: Unified rows that carry a ruled header (``── ± path ─────``) rather than the
#: bare ``± path`` label: a style that paints the whole row wants the rule too.
_RULED_STYLES = ("soft", "bar")

#: Unchanged rows shown either side of a change when ``context`` is not given.
DEFAULT_CONTEXT = 3

#: The fallback ``soft`` tints for a theme that sets no
#: ``diff_added_bg_style``/``diff_removed_bg_style`` of its own. Both
#: built-ins set the slots, so these only reach a hand-built ``Theme(...)``.
#: ``styles={"added_bg": ..., "removed_bg": ...}`` overrides them per call.
ADDED_TINT = "\x1b[48;2;22;52;32m"
REMOVED_TINT = "\x1b[48;2;58;24;28m"

#: Cells a tab advances to, the terminal's default tab stop.
_TAB_CELLS = ansi.TAB_CELLS

#: The style slots a host may override through ``styles=``.
_SLOTS = (
    "added",
    "removed",
    "added_marker",
    "removed_marker",
    "context",
    "muted",
    "gutter",
    "border",
    "added_bg",
    "removed_bg",
    "reset",
)


@dataclass(frozen=True)
class _Row:
    """One line of a diff body. ``0`` marks the column the line is absent from."""

    op: str
    old: int
    new: int
    text: str


@dataclass(frozen=True)
class _Hunk:
    rows: tuple[_Row, ...]
    fold: int
    """Unchanged rows hidden immediately above this hunk."""


@dataclass
class _Section:
    """One file's worth of diff: what a single ``render`` call paints."""

    path: str = ""
    binary: bool = False
    hunks: list[_Hunk] = field(default_factory=list)
    trailing: int = 0
    window: bool = False
    """The rows are a slice a host handed in, not a patch: no ``@@`` ranges."""


# -- public API --------------------------------------------------------------


def render(
    old: str,
    new: str,
    cols: int,
    *,
    path: str | None = None,
    style: str = "unified",
    context: int = DEFAULT_CONTEXT,
    emphasis: bool = False,
    styles: Mapping[str, str] | None = None,
) -> list[str]:
    """Rows showing what ``new`` changed in ``old``.

    Returns ``[]`` when the two texts are identical: an unchanged diff has
    nothing to paint, and the host decides whether to say so. A side holding a
    NUL byte is treated as binary and painted as a single ``binary`` row
    rather than dumped.
    """
    palette = _palette(styles)
    _check_style(style)
    cols = max(1, int(cols))
    section = _Section(path=path or "")
    if "\x00" in old or "\x00" in new:
        section.binary = True
        return _render(section, cols, style, palette, emphasis)
    section.hunks, section.trailing = _hunks(_diff_rows(old, new), max(0, int(context)))
    if not section.hunks:
        return []
    return _render(section, cols, style, palette, emphasis)


def render_patch(
    patch: str,
    cols: int,
    *,
    style: str = "unified",
    context: int = DEFAULT_CONTEXT,
    emphasis: bool = False,
    styles: Mapping[str, str] | None = None,
) -> list[str]:
    """Rows for a unified diff, the kind ``git diff`` writes.

    Every file in the patch gets its own header and hunk rows. ``context``
    narrows a hunk that carries more unchanged rows than asked for, and the
    rows the patch leaves out are counted from the ``@@`` ranges into
    ``··· N unchanged lines`` rows.
    """
    palette = _palette(styles)
    _check_style(style)
    cols = max(1, int(cols))
    rows: list[str] = []
    for section in _parse_patch(patch, max(0, int(context))):
        rows.extend(_render(section, cols, style, palette, emphasis))
    return rows


def render_rows(
    rows: Sequence[tuple[str, str | int, str]],
    cols: int,
    *,
    path: str | None = None,
    style: str = "unified",
    styles: Mapping[str, str] | None = None,
    emphasis: bool = False,
    language: str | None = None,
) -> list[str]:
    """Rows for a diff the host already holds line by line.

    A tool that hands back its own diff lines -- or a patch still being
    written -- has no old and new text left to compare, so it passes what it
    has: ``(op, number, text)`` triples with ``op`` one of ``" "``, ``"+"``,
    ``"-"`` for a content row and ``"~"`` for a run of unchanged rows the host
    has already folded, whose ``number`` is then the count of hidden lines.
    A content row's ``number`` is the row's line in the old file for a removal
    and in the new one otherwise; an empty number paints a blank gutter.

    The rows are a window, not a patch: no ``@@`` range labels are painted,
    because the host's slice is not the file's hunk.

    Content is syntax-highlighted when ``language`` names a grammar, or -- when
    ``language`` is ``None`` -- when ``path``'s extension maps to one, so a
    diff of a source file reads like the file. Pass ``language=""`` to paint
    plain text for a file whose extension lies.
    """
    palette = _palette(styles)
    _check_style(style)
    cols = max(1, int(cols))
    language = _language_for(path) if language is None else language
    section = _Section(path=path or "", window=True)
    pending = 0
    hunk: list[_Row] = []
    for op, number, text in rows:
        if op == "~":
            if hunk:
                section.hunks.append(_Hunk(rows=tuple(hunk), fold=pending))
                hunk = []
                pending = 0
            pending += _count(number)
            continue
        if op not in (" ", "+", "-"):
            continue
        number_value = _count(number)
        hunk.append(
            _Row(
                op,
                0 if op == "+" else number_value,
                0 if op == "-" else number_value,
                _painted(_clean(text), language),
            )
        )
    if hunk:
        section.hunks.append(_Hunk(rows=tuple(hunk), fold=pending))
        pending = 0
    section.trailing = pending
    return _render(section, cols, style, palette, emphasis)


# -- diff computation --------------------------------------------------------

#: Candidate row pairs the bounded search may visit before it gives up and
#: paints what it never searched as one whole-block replace. A 2 000-row file
#: of repeated blank lines costs ~2 M of these, so this is a second of work;
#: the same file twice as tall would cost four times that, and a diff that
#: degrades is better than a frame that never lands.
_MAX_COST = 4_000_000


def _lines(text: str) -> list[str]:
    """The text's lines, without their terminators and without a phantom last one."""
    if not text:
        return []
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


def _diff_rows(old: str, new: str) -> list[_Row]:
    """Every row of the file-to-file diff, context and all."""
    # Compare the rows as they will be painted: a difference the renderer
    # strips (trailing spaces, a tab's cells) is not a difference on screen.
    before = [_clean(line) for line in _lines(old)]
    after = [_clean(line) for line in _lines(new)]
    rows: list[_Row] = []
    for op, old_number, new_number in _diff_lines(before, after):
        left, right = old_number or 0, new_number or 0
        rows.append(_Row(op, left, right, after[right - 1] if right else before[left - 1]))
    return rows


def _diff_lines(
    old_lines: Sequence[str], new_lines: Sequence[str], *, max_cost: int = _MAX_COST
) -> list[tuple[str, int | None, int | None]]:
    """``(op, old_number, new_number)`` for every row of the line-to-line diff.

    ``op`` is ``" "``, ``"-"`` or ``"+"``; numbers are 1-based and the side a
    row is absent from is ``None``. The alignment itself is
    :func:`_matching_blocks`; this only turns blocks into rows.
    """
    rows: list[tuple[str, int | None, int | None]] = []
    old_from = new_from = 0
    for i, j, size in _matching_blocks(list(old_lines), list(new_lines), max_cost):
        rows += [("-", number, None) for number in range(old_from + 1, i + 1)]
        rows += [("+", None, number) for number in range(new_from + 1, j + 1)]
        rows += [(" ", i + offset + 1, j + offset + 1) for offset in range(size)]
        old_from, new_from = i + size, j + size
    rows += [("-", number, None) for number in range(old_from + 1, len(old_lines) + 1)]
    rows += [("+", None, number) for number in range(new_from + 1, len(new_lines) + 1)]
    return rows


def _matching_blocks(old: list[str], new: list[str], max_cost: int) -> list[tuple[int, int, int]]:
    """``(old_index, new_index, length)`` runs the two files share, in order.

    Three layers, each cheap first: the head and tail no alignment can
    reshuffle are trimmed off, a pair whose alignment has only one possible
    answer is read off in a single pass, and only a genuinely ambiguous pair
    reaches the bounded search.
    """
    old_len, new_len = len(old), len(new)
    if not old_len or not new_len:
        return []
    if old == new:
        return [(0, 0, old_len)]
    prefix, suffix = _common_ends(old, new)
    head = old[prefix : old_len - suffix]
    tail = new[prefix : new_len - suffix]
    middle = _unique_blocks(head, tail)
    if middle is None:
        middle = _search_blocks(head, tail, max_cost)
    blocks: list[tuple[int, int, int]] = []
    if prefix:
        blocks.append((0, 0, prefix))
    blocks.extend((i + prefix, j + prefix, size) for i, j, size in middle)
    if suffix:
        blocks.append((old_len - suffix, new_len - suffix, suffix))
    return blocks


def _common_ends(old: list[str], new: list[str]) -> tuple[int, int]:
    """Rows at each end that can be matched in place whatever the rest does.

    A row whose value occurs nowhere else in either file has one place it can
    be matched from, so trimming it cannot move an alignment. A value that
    does occur again is left in, because then it can: matching the second
    occurrence is a different, equally short script.
    """
    limit = min(len(old), len(new))
    prefix = 0
    while prefix < limit and old[prefix] == new[prefix]:
        prefix += 1
    if prefix:
        rest = set(old[prefix:])
        rest.update(new[prefix:])
        if any(line in rest for line in old[:prefix]):
            prefix = 0
    suffix = 0
    while suffix < limit - prefix and old[len(old) - 1 - suffix] == new[len(new) - 1 - suffix]:
        suffix += 1
    if suffix:
        head = set(old[: len(old) - suffix])
        head.update(new[: len(new) - suffix])
        if any(line in head for line in old[len(old) - suffix :]):
            suffix = 0
    return prefix, suffix


def _unique_blocks(a: list[str], b: list[str]) -> list[tuple[int, int, int]] | None:
    """The blocks when only one alignment is possible, ``None`` when not.

    Every value occurs at most once on each side and the shared values keep
    their order, so the longest common subsequence is the whole intersection:
    there is no pair of equally valid scripts for a tie-break to choose
    between, and the alignment is read off in one pass. Two files with no
    value in common come back as an empty block list.
    """
    if not a or not b:
        return []
    where: dict[str, int] = {}
    for j, line in enumerate(b):
        where[line] = -1 if line in where else j
    pairs: list[tuple[int, int]] = []
    seen: set[str] = set()
    last = -1
    shared = False
    for i, line in enumerate(a):
        if line in seen:
            return None
        seen.add(line)
        j = where.get(line)
        if j is None:
            continue
        shared = True
        if j < 0 or j <= last:
            return None
        last = j
        pairs.append((i, j))
    if not shared:
        # Nothing in one file is anywhere in the other: no alignment to weigh.
        return []
    blocks: list[tuple[int, int, int]] = []
    for i, j in pairs:
        if blocks and blocks[-1][0] + blocks[-1][2] == i and blocks[-1][1] + blocks[-1][2] == j:
            blocks[-1] = (blocks[-1][0], blocks[-1][1], blocks[-1][2] + 1)
            continue
        blocks.append((i, j, 1))
    return blocks


class _SearchExhaustedError(Exception):
    """The bounded search visited its whole budget of candidate pairs."""

    def __init__(self, left: int) -> None:
        super().__init__(left)
        self.left = left


def _search_blocks(a: list[str], b: list[str], max_cost: int) -> list[tuple[int, int, int]]:
    """Matching blocks from the bounded search, at most ``max_cost`` pairs deep.

    The recursion is the one :mod:`difflib` uses -- the leftmost longest
    common run, then the two sides of it in turn -- because that is the
    alignment this module has always painted, and the shapes it picks on
    repeated lines are part of the output. The scan itself runs over the
    positions of each line with the running match lengths in flat arrays
    instead of a dict per row, which is where the old time went.

    A search that runs out of budget keeps the runs it has already proved and
    leaves the rest of the text to be painted as a replace: a coarse diff
    beats quadratic work in a frame.
    """
    index: dict[str, list[int]] = {}
    for j, line in enumerate(b):
        index.setdefault(line, []).append(j)
    # A row of ``a`` is scanned once per range it falls in, so its places in
    # ``b`` are looked up once here rather than again on every pass.
    places = [index.get(line) for line in a]
    if not any(places):
        return []
    blocks: list[tuple[int, int, int]] = []
    budget = max_cost
    pending = [(0, len(a), 0, len(b))]
    try:
        while pending:
            alo, ahi, blo, bhi = pending.pop()
            i, j, size, budget = _longest_match(places, len(b), alo, ahi, blo, bhi, budget)
            if not size:
                continue
            blocks.append((i, j, size))
            pending.append((alo, i, blo, j))
            pending.append((i + size, ahi, j + size, bhi))
    except _SearchExhaustedError:
        # Out of budget: keep the runs already proved rather than claim a
        # diff nobody verified. The ranges never covered paint as a replace.
        pass
    blocks.sort()
    merged: list[tuple[int, int, int]] = []
    for i, j, size in blocks:
        if merged and merged[-1][0] + merged[-1][2] == i and merged[-1][1] + merged[-1][2] == j:
            merged[-1] = (merged[-1][0], merged[-1][1], merged[-1][2] + size)
            continue
        merged.append((i, j, size))
    return merged


def _longest_match(
    places: list[list[int] | None], total: int, alo: int, ahi: int, blo: int, bhi: int, budget: int
) -> tuple[int, int, int, int]:
    """The longest run of equal rows in one range, leftmost in ``a`` then ``b``.

    ``lengths[p]`` is the run ending at the row pair ``(i, p - 1 + blo)``. Two
    buffers take turns, so a value only ever travels one row, and ``stamps[p]``
    says which row wrote it: an entry left over from two rows back reads as no
    match, which is what difflib's dict rebuilding bought.
    """
    best_i, best_j, best = alo, blo, 0
    whole = not blo and bhi == total
    shift = 1 - blo
    width = bhi - blo + 1
    lengths = [0] * width
    stamps = [0] * width
    fresh: list[int] = [0] * width
    marks: list[int] = [0] * width
    row = 0
    for i in range(alo, ahi):
        row += 1
        positions = places[i]
        if not positions:
            budget -= 1
            if budget <= 0:
                raise _SearchExhaustedError(budget)
            continue
        budget -= 1 + len(positions)
        if budget <= 0:
            raise _SearchExhaustedError(budget)
        if whole:
            window = positions
        else:
            low = bisect_left(positions, blo)
            window = positions[low : bisect_left(positions, bhi, low)]
        previous = row - 1
        for j in window:
            slot = j + shift
            size = lengths[slot - 1] + 1 if stamps[slot - 1] == previous else 1
            fresh[slot] = size
            marks[slot] = row
            if size > best:
                best_i, best_j, best = i - size + 1, j - size + 1, size
        lengths, fresh = fresh, lengths
        stamps, marks = marks, stamps
    return best_i, best_j, best, budget


def _hunks(rows: Sequence[_Row], context: int) -> tuple[list[_Hunk], int]:
    """Group change rows with their context, and count what is left folded."""
    hunks: list[_Hunk] = []
    total = len(rows)
    index = 0
    previous_end = 0
    while index < total:
        if rows[index].op == " ":
            index += 1
            continue
        start = max(0, index - context)
        end = index
        cursor = index
        while cursor < total:
            if rows[cursor].op == " ":
                run = cursor
                while run < total and rows[run].op == " ":
                    run += 1
                # A run the context can bridge stays whole; a longer one ends
                # this hunk inside it and starts the next after it.
                if run == total or run - cursor > 2 * context:
                    end = min(total, cursor + context)
                    break
                cursor = run
                continue
            cursor += 1
            end = cursor
        body = tuple(rows[start:end])
        hunks.append(_Hunk(rows=body, fold=start - previous_end))
        previous_end = end
        index = end
    return hunks, total - previous_end


def _end_of(rows: Sequence[_Row]) -> int:
    """The last old line number a hunk covers."""
    start, length, _new_start, _new_len = _bounds(rows)
    return start + length


# -- patch parsing -----------------------------------------------------------

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_GIT_RE = re.compile(r"^diff --git a/(.+) b/(.+)$")
_PREFIX_RE = re.compile(r"^[ab]/")


def _parse_patch(patch: str, context: int) -> list[_Section]:
    """Split a unified patch into per-file sections of hunks.

    The ``@@`` counts decide where a hunk ends, not the shape of a line: a
    removed line reading ``-- x`` is written ``--- x``, which is
    indistinguishable from a file header except by position.
    """
    sections: list[_Section] = []
    section = _Section()
    body: list[_Row] = []
    old_line = 0
    new_line = 0
    old_left = 0
    new_left = 0

    def close_hunk() -> None:
        nonlocal body, old_left, new_left
        body = _trim(body, context) if body else []
        if body:
            rows = tuple(body)
            start, _length, _new_start, _new_len = _bounds(rows)
            above = section.hunks[-1] if section.hunks else None
            fold = start - 1 if above is None else start - _end_of(above.rows)
            section.hunks.append(_Hunk(rows=rows, fold=max(0, fold)))
        body = []
        old_left = new_left = 0

    lines = patch.split("\n")
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if line.endswith("\r"):
            line = line[:-1]
        if old_left <= 0 and new_left <= 0:
            if line.startswith("diff --git ") or line.startswith("diff "):
                close_hunk()
                if section.hunks or section.binary:
                    sections.append(section)
                section = _Section()
                match = _GIT_RE.match(line)
                if match:
                    section.path = _strip_prefix(match.group(2).strip())
                continue
            if line.startswith("Binary files ") or line.startswith("GIT binary patch"):
                close_hunk()
                section.binary = True
                continue
            if line.startswith(("rename to ", "copy to ")):
                section.path = _strip_prefix(line.split(" ", 2)[2].strip())
                continue
            if line.startswith("+++ "):
                name = line[4:].strip()
                if name and name != "/dev/null":
                    section.path = _strip_prefix(name)
                continue
            match = _HUNK_RE.match(line)
            if match:
                close_hunk()
                old_line = int(match.group(1))
                new_line = int(match.group(3))
                old_left = int(match.group(2)) if match.group(2) else 1
                new_left = int(match.group(4)) if match.group(4) else 1
            continue
        if line.startswith("\\"):
            # ``\ No newline at end of file`` annotates the row above.
            continue
        op = line[0] if line else " "
        if op not in " +-":
            # The hunks counts lie: give the line back to the header pass.
            close_hunk()
            index -= 1
            continue
        text = _clean(line[1:])
        if op == " ":
            body.append(_Row(" ", old_line, new_line, text))
            old_line += 1
            new_line += 1
            old_left -= 1
            new_left -= 1
        elif op == "-":
            body.append(_Row("-", old_line, 0, text))
            old_line += 1
            old_left -= 1
        else:
            body.append(_Row("+", 0, new_line, text))
            new_line += 1
            new_left -= 1
    close_hunk()
    if section.hunks or section.binary:
        sections.append(section)
    return sections


def _trim(rows: list[_Row], context: int) -> list[_Row]:
    """Cut a hunk's context back to ``context`` rows on each side."""
    leading = 0
    while leading < len(rows) and rows[leading].op == " ":
        leading += 1
    if leading == len(rows):
        return []
    trailing = 0
    while trailing < len(rows) and rows[len(rows) - 1 - trailing].op == " ":
        trailing += 1
    return rows[max(0, leading - context) : len(rows) - max(0, trailing - context)]


def _strip_prefix(name: str) -> str:
    """``b/src/x.py`` — the ``a/``/``b/`` git writes — back to ``src/x.py``."""
    return _PREFIX_RE.sub("", name) if name not in ("a", "b") else name


# -- row furniture -----------------------------------------------------------


def _palette(styles: Mapping[str, str] | None) -> dict[str, str]:
    """The style of every slot this module paints with."""
    current = theme.current()
    palette = {
        "added": current.diff_added_style,
        "removed": current.diff_removed_style,
        "added_marker": current.diff_added_marker_style,
        "removed_marker": current.diff_removed_marker_style,
        "context": current.diff_ctx_style,
        "muted": current.dim_style,
        # ``""`` when the gutter is the muted slot: the rows already open with
        # it, so re-emitting the same escape would only spend bytes.
        "gutter": _gutter_style(current),
        "border": current.divider_style,
        "added_bg": current.diff_added_bg_style or ADDED_TINT,
        "removed_bg": current.diff_removed_bg_style or REMOVED_TINT,
        "reset": ansi.RESET,
    }
    if not theme.color_enabled():
        # A tint and a reset are SGRs like any other: a no-colour terminal
        # gets none of them, not even the trailing one.
        palette["added_bg"] = palette["removed_bg"] = palette["reset"] = ""
    if styles:
        unknown = sorted(set(styles) - set(_SLOTS))
        if unknown:
            raise ValueError(f"Unknown diff style slot(s): {', '.join(unknown)}")
        palette.update({name: value for name, value in styles.items() if value is not None})
    return palette


def _gutter_style(active: theme.Theme) -> str:
    """The line-number column's escape, or ``""`` when it is ``dim_style``."""
    gutter = active.diff_gutter_style or active.dim_style
    return "" if gutter == active.dim_style else gutter


def _check_style(style: str) -> None:
    if style not in STYLES:
        raise ValueError(f"Unknown diff style {style!r}. Choose from: {', '.join(STYLES)}")


def _clean(text: str) -> str:
    """A file line made safe to paint: no control bytes, tabs at real stops."""
    return _expand_tabs(ansi.sanitize_text(text)).rstrip()


#: Extension -> the highlighter's grammar name. A path outside this map is
#: painted plain: a diff of a README should not guess at a grammar.
_LANGUAGE_BY_SUFFIX: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".rs": "rust",
    ".go": "go",
    ".rb": "ruby",
    ".java": "java",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".lua": "lua",
    ".sh": "bash",
    ".bash": "bash",
    ".zsh": "zsh",
    ".json": "json",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".sql": "sql",
    ".zig": "zig",
}


def _language_for(path: str | None) -> str:
    """The grammar a file's extension names, or ``""`` when it names none."""
    if not path:
        return ""
    return _LANGUAGE_BY_SUFFIX.get(os.path.splitext(path)[1].lower(), "")


def _painted(text: str, language: str) -> str:
    """``text`` highlighted for ``language``, or unchanged when there is none.

    A no-colour terminal gets none of it: the highlighter emits SGR escapes
    whatever the terminal supports, and a diff already respects ``NO_COLOR``.
    """
    if not language or not text or not theme.color_enabled():
        return text
    from ctx.term.markdown.code import highlight_line

    return highlight_line(text, language=language)


def _expand_tabs(text: str) -> str:
    """Tabs as spaces, to the next stop counted in cells rather than characters."""
    if "\t" not in text:
        return text
    out: list[str] = []
    used = 0
    for char in text:
        if char == "\t":
            pad = _TAB_CELLS - (used % _TAB_CELLS)
            out.append(" " * pad)
            used += pad
            continue
        out.append(char)
        used += ansi.char_width(char)
    return "".join(out)


def _display_path(path: str) -> str:
    """A path as the transcript names it: relative to the folder we run in."""
    if not path:
        return path
    with suppress(Exception):
        cwd = os.getcwd()
        absolute = os.path.abspath(path)
        if absolute == cwd:
            return "."
        if absolute.startswith(cwd.rstrip(os.sep) + os.sep):
            return os.path.relpath(absolute, cwd)
    return path


def _bold() -> str:
    """Bold for a file name, and nothing at all on a no-colour terminal."""
    return ansi.BOLD if theme.color_enabled() else ""


def _label(path: str, cols: int, palette: Mapping[str, str]) -> str:
    """``  ± path``: the one-row header the unified style paints."""
    muted, reset = palette["muted"], palette["reset"]
    return ansi.clip_ellipsis(f"  {muted}± {reset}{_bold()}{_display_path(path)}{reset}", cols)


def _ruled_label(path: str, cols: int, palette: Mapping[str, str]) -> str:
    """``── ± path ────────``: the header that stretches to the width."""
    muted, reset = palette["muted"], palette["reset"]
    prefix = f"  {muted}── ± {reset}{_bold()}{_display_path(path)}{reset}"
    fill = max(0, cols - ansi.width(prefix) - 1)
    return ansi.clip_ellipsis(f"{prefix} {muted}{ansi.repeat('─', fill)}{reset}", cols)


def _gutter_width(rows: Sequence[_Row]) -> int:
    """Cells every line-number column needs: the widest number in the diff."""
    widest = 1
    for row in rows:
        if row.old:
            widest = max(widest, len(str(row.old)))
        if row.new:
            widest = max(widest, len(str(row.new)))
    return widest


def _number(row: _Row) -> int:
    """The one number the unified gutter shows: the old side for a removal."""
    return row.old or row.new


def _gutter_number(row: _Row, gutter: int) -> str:
    """A row's number in ``gutter`` cells, or blanks when the host sent none."""
    return str(_number(row)).rjust(gutter) if (row.old or row.new) else " " * gutter


def _count(value: object) -> int:
    """A line number or folded-row count as an int, ``0`` for anything else."""
    text = str(value).strip()
    return int(text) if text.isdigit() else 0


def _accent(row: _Row, palette: Mapping[str, str]) -> str:
    """The ``bar`` style's one-cell accent: a removal's, an addition's, or air."""
    if row.op == "-":
        return f"{palette['removed_marker']}▎{palette['reset']}"
    if row.op == "+":
        return f"{palette['added_marker']}▎{palette['reset']}"
    return " "


def _count_text(count: int) -> str:
    noun = "line" if count == 1 else "lines"
    return f"{count} {noun} unchanged"


def _fold_text(count: int) -> str:
    return f"··· {_count_text(count)}"


def _fold_label(count: int, gutter: int, cols: int, palette: Mapping[str, str]) -> str:
    """``··· N unchanged lines``, aligned under the unified gutter."""
    text = f"{palette['muted']}  {' ' * gutter}   {_fold_text(count)}{palette['reset']}"
    return ansi.clip_ellipsis(text, cols)


def _gutter_fold(count: int, gutter: int, cols: int, palette: Mapping[str, str]) -> str:
    """A fold row in the shapes that keep a gutter: dots stand in for the number."""
    dots = "·" * min(3, gutter)
    text = f"{palette['muted']}  {dots.rjust(gutter)} │ {_count_text(count)}{palette['reset']}"
    return ansi.clip_ellipsis(text, cols)


def _boxed_fold(
    count: int, gutter: int, inner: int, border: str, palette: Mapping[str, str]
) -> str:
    """A fold row inside a card, its dots standing in for the number column."""
    message = f" {'·' * min(3, gutter)} │ {_count_text(count)}"
    message = ansi.clip_ellipsis(message, inner)
    pad = " " * max(0, inner - ansi.width(message))
    return f"  {border}│{message}{pad}│{palette['reset']}"


def _centred_fold(text: str, cols: int, muted: str, palette: Mapping[str, str]) -> str:
    """A fold row across the full width, for the side-by-side shape."""
    text = ansi.clip_ellipsis(text, max(1, cols - 2))
    return f"  {muted}{text.center(max(1, cols - 2))}{palette['reset']}"


def _hunk_label(bounds: tuple[int, int, int, int], palette: Mapping[str, str]) -> str:
    """``@@ -a,b +c,d @@``: which slice of the file these rows come from."""
    old_start, old_len, new_start, new_len = bounds
    return (
        f"{palette['muted']}  @@ -{_range(old_start, old_len)} "
        f"+{_range(new_start, new_len)} @@{palette['reset']}"
    )


def _range(start: int, length: int) -> str:
    return str(start) if length == 1 else f"{start},{length}"


def _bounds(rows: Sequence[_Row]) -> tuple[int, int, int, int]:
    """A hunk's ``@@`` numbers: where it starts in each side and how long it is."""
    old_len = sum(1 for row in rows if row.op != "+")
    new_len = sum(1 for row in rows if row.op != "-")
    # A hunk that opens with a deletion has no new number yet in its first
    # row, so each start is the first row that carries that side's number.
    old_start = next((row.old for row in rows if row.old), 0) or rows[0].new - 1
    new_start = next((row.new for row in rows if row.new), 0) or rows[0].old - 1
    return old_start, old_len, new_start, new_len


def _chunks(text: str, width: int) -> list[str]:
    """Wrap a line to ``width`` cells, hanging continuation rows under its indent.

    Word wrap first, so a sentence breaks at its spaces; a word too long for
    the row is then split on cell boundaries, which never cuts a two-cell
    glyph in half.
    """
    body = text.lstrip(" ")
    indent = min(len(text) - len(body), max(width // 2, 0), max(width - 1, 0))
    if not body:
        return [""]
    hang = " " * indent
    return [hang + line for line in _wrap_body(body, max(width - indent, 1))]


def _wrap_body(text: str, width: int) -> list[str]:
    """Greedy word wrap that keeps a run of spaces when it fits on the row.

    ``ansi.wrap`` joins words back with a single space, which is right for
    prose and wrong for code: ``x    = 1`` is aligned on purpose, and a tab
    expanded to its real stop has to survive as cells, not collapse to one.
    """
    if len(text) <= width and text.isascii() and text.isprintable() and "\t" not in text:
        # Plain ASCII of at most ``width`` cells: one cell per character, so
        # every token fits and the row is the line without its trailing
        # spaces. Most rows of a diff take this exit, before the tokenizer.
        return [text.rstrip()]
    lines: list[str] = []
    #: Tokens of the row being built. A list because ``row += token`` rebuilds
    #: the string on every word: quadratic over a long line, which a wrapped
    #: minified file or a one-line JSON payload reaches straight away.
    current: list[str] = []
    used = 0
    for token in _TOKEN_RE.findall(text):
        size = ansi.width(token)
        if used + size <= width:
            current.append(token)
            used += size
            continue
        row = "".join(current)
        if token.isspace():
            lines.append(row.rstrip())
            current = []
            used = 0
            continue
        if row.rstrip():
            lines.append(row.rstrip())
        # A word wider than the row is split on cell boundaries instead.
        pieces = ansi.hard_wrap(token, width)
        lines.extend(pieces[:-1])
        current = [pieces[-1]]
        used = ansi.width(pieces[-1])
    lines.append("".join(current).rstrip())
    return lines


def _look(row: _Row, palette: Mapping[str, str]) -> tuple[str, str, str]:
    """The marker, text style and background tint for one diff row."""
    if row.op == "-":
        return (
            f"{palette['removed_marker']}-{palette['reset']}",
            palette["removed"],
            palette["removed_bg"],
        )
    if row.op == "+":
        return (
            f"{palette['added_marker']}+{palette['reset']}",
            palette["added"],
            palette["added_bg"],
        )
    return " ", palette["context"], ""


def _binary_label(path: str, cols: int, palette: Mapping[str, str]) -> str:
    where = f"± {_display_path(path)} · " if path else ""
    return ansi.clip_ellipsis(f"  {palette['muted']}{where}binary{palette['reset']}", cols)


# -- emphasis ----------------------------------------------------------------

_TOKEN_RE = re.compile(r"\S+|\s+")


def _emphasised(rows: Sequence[_Row]) -> tuple[_Row, ...]:
    """Reverse-video the words that actually changed in paired -/+ rows."""
    out = list(rows)
    index = 0
    while index < len(out):
        if out[index].op != "-":
            index += 1
            continue
        removed = index
        while index < len(out) and out[index].op == "-":
            index += 1
        added = index
        while index < len(out) and out[index].op == "+":
            index += 1
        for offset in range(min(index - added, added - removed)):
            old_row = out[removed + offset]
            new_row = out[added + offset]
            old_text, new_text = _mark(old_row.text, new_row.text)
            if old_text != old_row.text or new_text != new_row.text:
                out[removed + offset] = replace(old_row, text=old_text)
                out[added + offset] = replace(new_row, text=new_text)
    return tuple(out)


def _mark(old: str, new: str) -> tuple[str, str]:
    """The two texts with their changed middle in reverse video."""
    if not old or not new or "\x1b" in old or "\x1b" in new:
        return old, new
    old_tokens = _TOKEN_RE.findall(old)
    new_tokens = _TOKEN_RE.findall(new)
    prefix = 0
    while (
        prefix < len(old_tokens)
        and prefix < len(new_tokens)
        and old_tokens[prefix] == new_tokens[prefix]
    ):
        prefix += 1
    suffix = 0
    while (
        suffix < len(old_tokens) - prefix
        and suffix < len(new_tokens) - prefix
        and old_tokens[-1 - suffix] == new_tokens[-1 - suffix]
    ):
        suffix += 1
    if not prefix and not suffix:
        # Nothing lines up word for word: the line is a rewrite, not an edit.
        return old, new
    old_head = sum(len(token) for token in old_tokens[:prefix])
    new_head = sum(len(token) for token in new_tokens[:prefix])
    old_tail = sum(len(token) for token in old_tokens[len(old_tokens) - suffix :])
    new_tail = sum(len(token) for token in new_tokens[len(new_tokens) - suffix :])
    return (
        ansi.mark_matches(old, [(old_head, len(old) - old_tail)]),
        ansi.mark_matches(new, [(new_head, len(new) - new_tail)]),
    )


# -- styles ------------------------------------------------------------------


#: Below this width a style's pinned cells -- the gutter, the marker column,
#: a box edge -- can reach the pane's edge before the text column does, so
#: each row is measured and cut. Above it every shape fits by construction.
_NARROW = 32


def _fit(row: str, cols: int) -> str:
    """``row`` cut to ``cols`` cells: the pane's width, whatever size it is."""
    return row if ansi.width(row) <= cols else ansi.clip(row, cols)


def _render(
    section: _Section, cols: int, style: str, palette: Mapping[str, str], emphasis: bool
) -> list[str]:
    if style == "card":
        rows = _card(section, cols, palette, emphasis)
    elif style == "split":
        rows = _split(section, cols, palette, emphasis)
    else:
        rows = _unified(section, cols, palette, emphasis, style)
    if cols < _NARROW:
        # A row is pinned to a gutter and a marker before any text fits, so in
        # a pane narrower than those (a diff in a split sidebar) the row keeps
        # its shape and is cut here instead of wrapping and tearing the pane.
        return [_fit(row, cols) for row in rows]
    return rows


def _rows_of(section: _Section, emphasis: bool) -> list[tuple[_Hunk, Sequence[_Row]]]:
    return [(hunk, _emphasised(hunk.rows) if emphasis else hunk.rows) for hunk in section.hunks]


def _unified(
    section: _Section,
    cols: int,
    palette: Mapping[str, str],
    emphasis: bool,
    style: str = "unified",
) -> list[str]:
    """One column: gutter, marker, text -- the transcript's diff shape.

    ``soft`` paints each changed row's whole column with its tint and ``bar``
    spends one cell on a coloured accent bar, which costs that cell out of the
    text column so neither shape can push a row past ``cols``.
    """
    if section.binary:
        return [_binary_label(section.path, cols, palette)]
    muted, reset = palette["muted"], palette["reset"]
    gutter_style = palette["gutter"]
    out: list[str] = []
    if section.path:
        out.append(
            _ruled_label(section.path, cols, palette)
            if style in _RULED_STYLES
            else _label(section.path, cols, palette)
        )
    gutter = _gutter_width([row for hunk in section.hunks for row in hunk.rows])
    width = max(1, cols - gutter - (8 if style == "bar" else 7))
    several = len(section.hunks) > 1 and not section.window
    fold_row = _gutter_fold if style in _RULED_STYLES else _fold_label
    for hunk, rows in _rows_of(section, emphasis):
        if hunk.fold:
            out.append(fold_row(hunk.fold, gutter, cols, palette))
        if several:
            out.append(_hunk_label(_bounds(rows), palette))
        for row in rows:
            mark, fg, bg = _look(row, palette)
            for index, chunk in enumerate(_chunks(row.text, width)):
                number = _gutter_number(row, gutter) if index == 0 else " " * gutter
                sign = mark if index == 0 else f"{muted}↪{reset}"
                cell = f"{gutter_style}{number}{muted}" if gutter_style else number
                lead = f"{muted}  {cell} │{reset}"
                if style == "bar":
                    out.append(f"{lead}{_accent(row, palette)}{sign} {fg}{chunk}{reset}")
                elif style == "soft":
                    # The marking cell is always spent; only a changed row
                    # carries its tint out to the end of the column.
                    pad = " " * max(0, width - ansi.width(chunk)) if bg else ""
                    out.append(f"{lead} {sign} {bg}{fg}{chunk}{pad}{reset}")
                else:
                    out.append(f"{lead}{sign} {fg}{chunk}{reset}")
    if section.trailing:
        out.append(fold_row(section.trailing, gutter, cols, palette))
    return out


def _card(section: _Section, cols: int, palette: Mapping[str, str], emphasis: bool) -> list[str]:
    """The unified rows inside a rounded box, one box per file."""
    if section.binary:
        return [_binary_label(section.path, cols, palette)]
    inner = max(1, cols - 4)
    muted = palette["muted"]
    gutter_style = palette["gutter"]
    border = palette["border"]
    out: list[str] = []
    if section.path:
        title = f" ± {_display_path(section.path)} "
        fill = max(0, inner - ansi.width(title) - 1)
        out.append(
            ansi.clip_ellipsis(
                f"  {muted}╭─{palette['reset']}{_bold()}{title}{palette['reset']}"
                f"{muted}{ansi.repeat('─', fill)}╮{palette['reset']}",
                cols,
            )
        )
    else:
        out.append(f"  {muted}╭{ansi.repeat('─', inner)}╮{palette['reset']}")
    gutter = _gutter_width([row for hunk in section.hunks for row in hunk.rows])
    width = max(1, inner - gutter - 7)
    for hunk, rows in _rows_of(section, emphasis):
        if hunk.fold:
            out.append(_boxed_fold(hunk.fold, gutter, inner, border, palette))
        for row in rows:
            mark, fg, bg = _look(row, palette)
            for index, chunk in enumerate(_chunks(row.text, width)):
                number = str(_number(row)).rjust(gutter) if index == 0 else " " * gutter
                sign = mark if index == 0 else f"{muted}↪{palette['reset']}"
                pad = " " * max(0, width - ansi.width(chunk))
                body = (
                    f"{bg}{fg}{chunk}{pad}{palette['reset']}"
                    if bg
                    else f"{fg}{chunk}{pad}{palette['reset']}"
                )
                cell = f"{gutter_style}{number}{muted}" if gutter_style else number
                out.append(
                    f"  {border}│{palette['reset']} {cell} │{palette['reset']} {sign} "
                    f"{body} {border}│{palette['reset']}"
                )
    if section.trailing:
        out.append(_boxed_fold(section.trailing, gutter, inner, border, palette))
    out.append(f"  {muted}╰{ansi.repeat('─', inner)}╯{palette['reset']}")
    return out


def _split(section: _Section, cols: int, palette: Mapping[str, str], emphasis: bool) -> list[str]:
    """Old and new side by side, the same line pair sharing a row."""
    if section.binary:
        return [_binary_label(section.path, cols, palette)]
    muted = palette["muted"]
    divider = f"{muted}│{palette['reset']}"
    out: list[str] = []
    if section.path:
        out.append(_ruled_label(section.path, cols, palette))
    gutter = _gutter_width([row for hunk in section.hunks for row in hunk.rows])
    column = max(1, (cols - 5) // 2)
    width = max(1, column - gutter - 3)
    for hunk, rows in _rows_of(section, emphasis):
        if hunk.fold:
            out.append(_centred_fold(_fold_text(hunk.fold), cols, muted, palette))
        index = 0
        while index < len(rows):
            row = rows[index]
            if row.op == " ":
                left = _cell(row.old, " ", row.text, gutter, width, "context", "", palette)
                right = _cell(row.new, " ", row.text, gutter, width, "context", "", palette)
                out.append(f"  {left[0]} {divider} {right[0]}")
                index += 1
                continue
            removed: list[_Row] = []
            added: list[_Row] = []
            while index < len(rows) and rows[index].op == "-":
                removed.append(rows[index])
                index += 1
            while index < len(rows) and rows[index].op == "+":
                added.append(rows[index])
                index += 1
            left_rows = [
                _cell(item.old, "-", item.text, gutter, width, "removed", "removed_bg", palette)
                for item in removed
            ]
            right_rows = [
                _cell(item.new, "+", item.text, gutter, width, "added", "added_bg", palette)
                for item in added
            ]
            for offset in range(max(len(left_rows), len(right_rows))):
                left = left_rows[offset] if offset < len(left_rows) else [" " * column]
                right = right_rows[offset] if offset < len(right_rows) else [" " * column]
                for line_index in range(max(len(left), len(right))):
                    pair_left = left[line_index] if line_index < len(left) else " " * column
                    pair_right = right[line_index] if line_index < len(right) else " " * column
                    out.append(f"  {pair_left} {divider} {pair_right}")
    if section.trailing:
        out.append(_centred_fold(_fold_text(section.trailing), cols, muted, palette))
    return out


def _cell(
    number: int,
    marker: str,
    text: str,
    gutter: int,
    width: int,
    slot: str,
    tint: str,
    palette: Mapping[str, str],
) -> list[str]:
    """One side of a split row: its number, marker and wrapped text."""
    muted = palette["muted"]
    gutter_style = palette["gutter"]
    fg = palette[slot]
    bg = palette[tint] if tint else ""
    column = gutter + width + 3
    cells: list[str] = []
    for index, chunk in enumerate(_chunks(text, width)):
        label = (str(number) if number else "").rjust(gutter) if index == 0 else " " * gutter
        sign = marker if index == 0 else f"{muted}↪{palette['reset']}"
        pad = " " * max(0, width - ansi.width(chunk))
        body = f"{fg}{sign} {chunk}{pad}{palette['reset']}"
        cell = f"{muted}{gutter_style}{label}{muted}" if gutter_style else f"{muted}{label}"
        cells.append(f"{cell} {palette['reset']}{bg}{body}")
        if ansi.width(cells[-1]) < column:
            cells[-1] += " " * (column - ansi.width(cells[-1]))
    return cells
