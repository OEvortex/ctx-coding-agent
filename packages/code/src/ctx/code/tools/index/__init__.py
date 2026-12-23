"""The `index` tool: a file's shape instead of its bytes.

A skeleton is every type, function and constant a file defines, with the line span its body
occupies and a compressed signature — an agent that would spend 3,000 tokens reading a whole
file spends 269 on its skeleton, or 25 on the one definition it asked for.

Split by responsibility: :mod:`.skeleton` is the item tree, the terse renderer and the parse
back, :mod:`.specs` the per-language node tables, :mod:`.retrieve` the budgeted, focused and
line-window views, :mod:`.scan` the directory walk, and :mod:`.tool` the agent-facing tool.
"""

from __future__ import annotations

from .retrieve import at_view, budget_view, focus_view
from .scan import iter_files
from .skeleton import Item, Skeleton, estimate_tokens, index_file, index_source, parse_terse
from .tool import IndexParams, IndexTool

__all__ = [
    "IndexParams",
    "IndexTool",
    "Item",
    "Skeleton",
    "at_view",
    "budget_view",
    "estimate_tokens",
    "focus_view",
    "index_file",
    "index_source",
    "iter_files",
    "parse_terse",
]
