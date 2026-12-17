"""Generative UI for the terminal: a model streams a small declarative
program, this package parses it incrementally and paints it as styled rows.

This is the terminal port of the "Intelligent UI" pattern (see the thesysdev
open-intelligent-ui reference): the model does not answer in prose alone, it
composes an answer out of a fixed catalog of components, binds inputs to
``$variables``, computes everything shown from them with ``@functions``, and
the host renders the result *while it streams*.

The language is OpenUI Lang 1.0 (line-oriented assignments)::

    root = Col([head, controls, total], 2)
    $people = 4
    head = Title("Split for " + $people, "lg")
    controls = Slider($people, 1, 12, 1, "People")
    total = Text("Each pays " + @Format(@Round(96 / @Max([$people, 1]), 2), "currency"))

Terminal adaptations versus the web reference:

* Interactive components are reached with Tab / Shift-Tab (or arrows on
  buttons) and operated with arrows, space and typing, mirroring
  :class:`ctx.term.menu.Menu` and the ``ask_user`` block -- or with the
  mouse, when the host routes mouse reports to :meth:`GenUI.handle_mouse`:
  clicking focuses and applies a widget (sliders take their value from the
  column and drag, choices pick the clicked option, buttons activate),
  moving hovers, and the wheel steps the widget under the pointer. While a
  program is still streaming it is display-only; the host decides when to
  route input to it (``@ToAssistant`` / ``@CopyToClipboard`` / ``@OpenUrl``
  surface as drained actions rather than side effects).
* Width is terminal cells, not pixels. ``Row``/``Grid``/``Card`` allocate
  cells through :mod:`ctx.term.ansi` measurements; ``Chart`` is ASCII bars,
  sparklines or a stacked proportion bar; ``Math`` goes through
  :mod:`ctx.term.latex`; ``Text``/``Markdown`` through
  :mod:`ctx.term.markdown`.
* Components with no honest terminal form degrade instead of failing:
  ``Map`` becomes a numbered place list, ``SearchImage``/``Image`` a labelled
  placeholder, ``Svg`` a caption, ``HtmlView``/``YouTube`` a text stub,
  ``Carousel``/``Popover``/``Flashcard`` flatten to their content.

Hosts normally do not call the parser directly. Wrap a program in a block
whose ``rows(width)`` returns ``GenUI(source).render(width, streaming=...)``
and route keys to ``handle_key`` when the block is focused; feed it from a
fenced ```` ```genui ```` segment (see :func:`extract_segments`) or from a
whole response that is one program, steered by :func:`system_prompt`.

Layout of the package, in the order a program flows through it:

==============================  =============================================
:mod:`.parser`                  source text -> ``_Program`` of expression
                                nodes; incremental tokenizer for the line a
                                stream is still growing
:mod:`.analysis`                AST walks: which ``$variables`` / definitions
                                a node reads, nondeterminism
:mod:`.values`                  value helpers and component-node accessors
:mod:`.functions`               the ``@function`` catalog
:mod:`.aggregate`               the row-shaping ``@functions`` (``GroupBy``,
                                ``Sort``, ``Histogram``, ...)
:mod:`.evaluator`               evaluates a program against ``$state``, with
                                a memo across renders
:mod:`.widgets`                 ``_Ctx`` (one paint pass) and ``_Focusable``
:mod:`.style`                   icons and ``Color`` -> SGR
:mod:`.layout`                  text measuring/wrapping and ``Col``/``Row``
                                placement
:mod:`.charts`                  ``Table`` and ``Chart`` rendering
:mod:`.renderer`                the component renderer
:mod:`.runtime`                 :class:`GenUI`: streaming, keys, mouse,
                                actions
:mod:`.segments`                fenced ```` ```genui ```` blocks in a reply
:mod:`.prompt`                  the system prompts for a model
:mod:`.params`                  argument names for named-argument calls
:mod:`.validate`                static checks and hints (``validate(source)``)
==============================  =============================================
"""

from __future__ import annotations

from .prompt import fence_prompt, system_prompt
from .runtime import GenUI, parse_mouse_event, render
from .segments import Segment, extract_segments
from .validate import validate

__all__ = [
    "GenUI",
    "Segment",
    "extract_segments",
    "fence_prompt",
    "parse_mouse_event",
    "render",
    "system_prompt",
    "validate",
]
