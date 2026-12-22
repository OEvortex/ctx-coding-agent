"""Native text rendering for Mermaid diagrams (stdlib only).

``render(source, cols)`` turns Mermaid source into terminal rows:

* ``flowchart`` / ``graph`` in ``TD``/``TB`` and ``LR``/``RL`` directions:
  layered boxes (the common bracket shapes) joined by box-drawing routes,
  with edge labels, self-loops, cycles and skipping edges;
* ``sequenceDiagram``: participants as boxes over lifelines, arrows with
  labels, self messages and notes.

The output is plain Unicode text sized to *cols*; ``None`` means the source is
not a diagram this renderer understands, and callers should fall back to
showing the source as a code block. ``markdown.render`` does that
automatically for ```` ```mermaid ```` fences -- the module is registered as a
fence renderer on import of :mod:`ctx.term.markdown`.
"""

from __future__ import annotations

import re
from functools import lru_cache

from ctx.term import ansi

from . import flowchart, sequence

__all__ = ["flowchart", "render", "sequence"]

_SEQUENCE = re.compile(r"^\s*sequenceDiagram\b", re.IGNORECASE)


@lru_cache(maxsize=256)
def _cached(source: str, cols: int, dash_width: int) -> tuple[str, ...] | None:
    rows = _render(source, cols)
    return None if rows is None else tuple(rows)


def render(source: str, cols: int = 80) -> list[str] | None:
    """Diagram rows for *source*, or ``None`` when it is not understood."""
    if cols <= 0:
        return []
    rows = _cached(source, cols, ansi.char_width("─"))
    return None if rows is None else list(rows)


def _render(source: str, cols: int) -> list[str] | None:
    text = source.strip("\n")
    first = ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("%%"):
            first = stripped
            break
    if not first:
        return None
    if _SEQUENCE.match(first):
        return sequence.render(text, cols)
    return flowchart.render(text, cols)
