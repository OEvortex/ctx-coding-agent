"""Generic terminal chrome: rules, status lines, chips, pills and boot frames.

Every terminal UI draws the same handful of shapes — a rule above the composer,
a status row with a right-aligned note, a row of chips, a centred clickable
pill, and a boot frame that fills the screen while the real UI loads. None of
them carry product semantics: the host supplies the words and the colours come
from :mod:`ctx.term.theme`.

The layout is cell-accurate: widths are measured with :mod:`ctx.term.ansi`, so a
row clipped here never wraps a lone wide glyph onto the next line.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from ctx.term import ansi
from ctx.term import theme as _theme
from ctx.term.composer import prompt_row, render_rows

#: Corner set per ``style=``: top-left, top-right, bottom-left, bottom-right,
#: horizontal, vertical.
_BORDERS: dict[str, tuple[str, str, str, str, str, str]] = {
    "round": ("╭", "╮", "╰", "╯", "─", "│"),
    "heavy": ("┏", "┓", "┗", "┛", "━", "┃"),
    "ascii": ("+", "+", "+", "+", "-", "|"),
    "none": ("", "", "", "", "", ""),
}


def rule(cols: int) -> str:
    """A full-width divider in the theme's divider slot."""
    t = _theme.current()
    bar = ansi.repeat("─", max(1, cols))
    return f"{t.divider_style}{bar}{ansi.RESET}"


def status_line(*, cols: int, left: str, right: str = "") -> str:
    """``left`` clipped into the width, ``right`` pinned to the right edge.

    The left side keeps whatever cells the right note leaves it; when the note
    is wider than the row the left side is clipped instead and the note is
    dropped, because half a status line is worse than a short one.
    """
    t = _theme.current()
    right_width = ansi.width(right)
    left_budget = cols - right_width - 1 if right and cols > right_width else cols
    left_text = ansi.clip_ellipsis(left, max(0, left_budget))
    row = f"{t.statusline_style}{left_text}{ansi.RESET}"
    if right:
        pad = cols - ansi.width(left_text) - right_width
        if pad > 0:
            row += " " * pad + f"{t.dim_style}{right}{ansi.RESET}"
        else:
            row = f"{t.statusline_style}{ansi.clip_ellipsis(left, cols)}{ansi.RESET}"
    return ansi.pad(row, cols) if ansi.width(row) < cols else ansi.clip(row, cols)


def centered_pill(label: str, *, cols: int, uri: str | None = None) -> str:
    """``label`` centred in a coloured pill, clickable when ``uri`` is set."""
    t = _theme.current()
    label = ansi.clip_ellipsis(label, max(1, cols - 2))
    text = f" {label} "
    left = max(0, (cols - ansi.width(text)) // 2)
    right = max(0, cols - ansi.width(text) - left)
    body = f"{t.tooltip_style}{text}{ansi.RESET}"
    if uri:
        body = ansi.osc8(uri, body)
    return " " * left + body + " " * right


def chip_row(chips: Sequence[str], *, cols: int, hint: str = "", marker: str = "⧉ ") -> str:
    """A row of ``marker``-prefixed chips, with a dim ``hint`` after them."""
    t = _theme.current()
    text = "  ".join(f"{marker}{chip}" for chip in chips)
    body = f"{text}   {ansi.DIM_OFF}{hint}" if text and hint else text or hint
    return ansi.clip_ellipsis(f"  {t.tag_style}{body}{ansi.RESET}", cols)


def input_block(
    text: str,
    cursor: int,
    *,
    cols: int,
    max_rows: int,
    prompt: str | None = None,
    above: Sequence[str] = (),
    secret: bool = False,
    scroll: int | None = None,
) -> tuple[list[str], tuple[int, int] | None]:
    """Rules, an optional prompt label, extra rows, the composer, and the caret.

    Returns the rows and the caret's ``(row, column)`` inside them, or ``None``
    when a pinned window leaves the caret off screen. ``above`` is for a host's
    own strip, such as a row of attachments, that belongs between the prompt and
    the text.
    """
    rows = [rule(cols)]
    if prompt is not None:
        rows.append(prompt_row(prompt, cols))
    rows.extend(above)
    composer, caret_row, caret_col = render_rows(
        text, cursor, cols, max_rows, secret=secret, scroll=scroll
    )
    at = len(rows)
    rows.extend(composer)
    caret: tuple[int, int] | None = (
        None if caret_row < 0 or caret_row >= len(composer) else (at + caret_row, caret_col)
    )
    return rows, caret


def frame(head: Sequence[str], foot: Sequence[str], *, rows: int) -> list[str]:
    """Top-align ``head`` above ``foot`` and clip or pad to exactly ``rows``.

    A boot frame and the real frame are the same shape: content grows downward
    from the head, the composer owns the last rows, and the result is always
    the terminal's height so a repaint never scrolls the screen.
    """
    rows = max(1, rows)
    area = max(1, rows - len(foot))
    body = list(head)[:area]
    body += [""] * (area - len(body))
    out = body + list(foot)
    if len(out) > rows:
        return out[:rows]
    return [*out, *([""] * (rows - len(out)))]


def box(
    body: Sequence[str],
    cols: int,
    *,
    title: str | None = None,
    right: str | None = None,
    foot: str | None = None,
    foot_right: str | None = None,
    style: str = "round",
    theme: _theme.Theme | None = None,
    note_share: int = 3,
) -> list[str]:
    """``body`` inside a frame ``cols`` cells wide, rules top and bottom.

    ``title``/``right`` share the top rule, the title first and the note pinned
    to the right end (``╭─ Plan ────── 2/3 ─╮``); ``foot``/``foot_right`` do
    the same on the bottom one (``╰─ 3 files ────── 2/3 ─╯``). Every slot may
    be omitted. All are clipped with :func:`ctx.term.ansi.clip_ellipsis`, so a
    long name costs its own text and never pushes a corner off the row. Body
    rows are clipped and padded to the inner width, so every returned row is
    exactly ``cols`` cells -- including on a CJK title and at widths too narrow
    to hold a frame (below three columns the box degrades to a rule, clipped
    rows and a rule).

    ``note_share`` is the divisor a right-hand note is clipped to when it and
    its left label do not both fit: ``3`` (default) always let the title keep
    two-thirds, but a caller that wants the note to hold half passes ``2``.
    With no note on a rule it has no effect.

    ``style`` chooses the corners: ``round`` (default), ``heavy``, ``ascii``
    or ``none``. ``none`` drops the frame entirely and returns the body rows
    on their own. Borders paint in the theme's divider slot, the labels bold,
    the notes dim.
    """
    if style not in _BORDERS:
        raise ValueError(f"Unknown box style {style!r}. Choose from: {', '.join(_BORDERS)}")
    t = theme or _theme.current()
    width = max(1, int(cols))
    rows = list(body)
    top_left, top_right, bottom_left, bottom_right, across, down = _BORDERS[style]
    if style == "none":
        return [ansi.pad(ansi.clip(row, width), width) for row in rows]
    if width < 3:
        # No room for a wall and a body cell between two corners.
        return [
            f"{t.divider_style}{ansi.repeat(across, width)}{ansi.RESET}",
            *(ansi.pad(ansi.clip(row, width), width) for row in rows),
            f"{t.divider_style}{ansi.repeat(across, width)}{ansi.RESET}",
        ]
    inner = width - 2
    top = _edge_rule(inner, title, right, across, t, note_share)
    bottom = _edge_rule(inner, foot, foot_right, across, t, note_share)
    out = [f"{t.divider_style}{top_left}{top}{top_right}{ansi.RESET}"]
    for row in rows:
        out.append(
            f"{t.divider_style}{down}{ansi.RESET}"
            f"{ansi.pad(ansi.clip(row, inner), inner)}"
            f"{t.divider_style}{down}{ansi.RESET}"
        )
    out.append(f"{t.divider_style}{bottom_left}{bottom}{bottom_right}{ansi.RESET}")
    return out


def card(
    body: Sequence[str],
    cols: int,
    *,
    title: str | None = None,
    right: str | None = None,
    foot: str | None = None,
    foot_right: str | None = None,
    style: str = "round",
    theme: _theme.Theme | None = None,
    note_share: int = 3,
) -> list[str]:
    """A :func:`box` with breathing room: one blank row inside each edge and a
    one-cell inset for the body, the shape a summary panel wants.

    Extra rows cost height, never width: the result is still exactly ``cols``
    wide and every body row is clipped at the inset.
    """
    inset = [text if not text else f" {text}" for text in body]
    return box(
        ["", *inset, ""],
        cols,
        title=title,
        right=right,
        foot=foot,
        foot_right=foot_right,
        style=style,
        theme=theme,
        note_share=note_share,
    )


def _edge_rule(
    inner: int, left: str | None, right: str | None, across: str, t: _theme.Theme, note_share: int
) -> str:
    """The inner cells of a rule: ``─ left ───── right ─``.

    One horizontal cell sits at each end, so the corners read as continuation.
    The note is clipped to ``1/note_share`` of the room before the label spends
    what is left, which keeps the name recognisable in a narrow box. The same
    shape paints the top rule (``title``/``right``) and the bottom
    (``foot``/``foot_right``).
    """
    label = f" {left} " if left else ""
    note = f" {right} " if right else ""
    room = inner - 2
    if room <= 0 or not (label or note):
        return ansi.repeat(across, max(0, inner))
    if label and note:
        if ansi.width(label) + ansi.width(note) > room:
            # Two cells of note read as a bare ellipsis; the label is worth
            # more than that, so a share under three cells drops it.
            share = room // max(1, note_share)
            note = "" if share < 3 else ansi.clip_ellipsis(note, share)
            label = ansi.clip_ellipsis(label, max(0, room - ansi.width(note)))
    elif label:
        label = ansi.clip_ellipsis(label, room)
    else:
        note = ansi.clip_ellipsis(note, room)
    fill = max(0, room - ansi.width(label) - ansi.width(note))
    # ``tag_style`` is the bold foreground both built-ins and host palettes
    # already carry, so a passed-in theme styles its own title.
    return (
        f"{across}{t.tag_style}{label}{ansi.RESET}{t.divider_style}"
        f"{ansi.repeat(across, fill)}{ansi.RESET}{t.dim_style}{note}{ansi.RESET}"
        f"{t.divider_style}{across}"
    )


#: The spinner's frames: a braille wheel, the set the agent transcript uses.
SPINNER: tuple[str, ...] = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def progress(fraction: float, cols: int, *, filled: str = "█", empty: str = "░") -> str:
    """A meter exactly ``cols`` cells wide: ``████░░░░░░``.

    ``fraction`` is out of one and clamps to ``0..1``; a NaN reads as empty
    rather than painting a broken row. The two glyphs may be
    anything -- a wide glyph still yields exactly ``cols`` cells, because the
    bar is laid out with :func:`ctx.term.ansi.repeat`.
    """
    width = max(0, int(cols))
    if width == 0:
        return ""
    ratio = 0.0 if math.isnan(fraction) else min(1.0, max(0.0, float(fraction)))
    lit = int(ratio * width + 0.5)
    return ansi.repeat(filled, lit) + ansi.repeat(empty, width - lit)


def spinner(frame: int, *, reduced: bool | None = None) -> str:
    """One cell of the spinner wheel for ``frame``.

    Frames advance by one per call (the host owns the clock). ``reduced``
    holds the first frame still -- a spinner is information, not decoration,
    and a frozen one still says "in flight". ``None`` asks
    :func:`ctx.term.theme.reduced_motion`, so a host that honours
    ``VX_REDUCED_MOTION`` can pass nothing.
    """
    still = _theme.reduced_motion() if reduced is None else reduced
    if still:
        return SPINNER[0]
    return SPINNER[int(frame) % len(SPINNER)]
