"""HTML plus a small Textual-like CSS subset, rendered to terminal rows.

The package is split by responsibility:

* :mod:`.model` -- styles, overrides, nodes and the shared constants.
* :mod:`.properties` -- CSS declarations mapped onto style overrides.
* :mod:`.selectors` -- selector parsing, matching, specificity, the stylesheet.
* :mod:`.parser` -- stdlib ``html.parser`` into the element tree.
* :mod:`.view` -- ``HTMLView``, the block/inline/flex/grid renderer.
* :mod:`.builders` -- ``HTML``/``CSS`` document builders and inline helpers.

The public API is unchanged::

    render(html, cols, css="") -> list[str]
"""

from .builders import CSS, HTML, b, code, i, link, mark, raw, s, small, span, u
from .view import HTMLView, render

__all__ = [
    "CSS",
    "HTML",
    "HTMLView",
    "b",
    "code",
    "i",
    "link",
    "mark",
    "raw",
    "render",
    "s",
    "small",
    "span",
    "u",
]
