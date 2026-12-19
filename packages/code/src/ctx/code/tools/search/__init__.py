"""The search tool: find text or files in one call, fast, on any machine.

Split by responsibility: :mod:`.params` is the validated request,
:mod:`.results` the hit/outcome types and the backend runner, :mod:`.backends`
the content ladder, :mod:`.files` the file ladder, :mod:`.ast` the AST ladder,
:mod:`.ladder` their entry point, and :mod:`.render` the result formatting.

The reason this exists as a tool rather than a bash command is the ladder:

    ripgrep  ->  git grep -E  ->  git ls-files | xargs grep  ->  Python

Each rung is a fallback for the rung above, and the last rung is Python itself,
which means the tool can never be *unavailable*: on a machine with nothing
installed it still answers, just slower.
"""

from __future__ import annotations

from .backends import _refusal, _run, _wanted
from .params import SearchParams
from .render import SearchTool
from .shared import _GIT_ROOTS, COUNT_CAP, MAX_HIT_TEXT, _which

__all__ = [
    "COUNT_CAP",
    "MAX_HIT_TEXT",
    "_GIT_ROOTS",
    "SearchParams",
    "SearchTool",
    "_refusal",
    "_run",
    "_wanted",
    "_which",
]
