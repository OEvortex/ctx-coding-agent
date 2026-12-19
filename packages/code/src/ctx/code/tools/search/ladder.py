"""The content ladder entry point: try each rung in order."""

from __future__ import annotations

from pathlib import Path

from .backends import _candidates, _count_alternatives, _git_grep, _rg_search, _scan
from .params import SearchParams
from .results import Outcome
from .shared import _git_root

# =================================================================================================
# The ladder
# =================================================================================================


async def _content_ladder(params: SearchParams, scope: Path, cwd: Path) -> Outcome:
    for rung in (_rg_search, _git_grep):
        outcome = await rung(params, scope, cwd)
        if outcome is not None:
            break
    else:
        backend = "git files" if _git_root(scope) is not None else "python"
        outcome = _scan(params, _candidates(scope, params), cwd, backend)
    _count_alternatives(params, outcome)
    if outcome.empty():
        # The count is the answer to "did you even look where I think you did".
        outcome.scanned = len(_candidates(scope, params))
    return outcome
