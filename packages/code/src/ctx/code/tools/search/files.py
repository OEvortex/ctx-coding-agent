"""The file ladder: fd, then ripgrep --files, then the walk."""

from __future__ import annotations

from pathlib import Path

from . import shared
from .backends import _candidates, _ignore_glob, _name_globs, _rel, _trim
from .params import SearchParams
from .results import Outcome, _run, _text
from .shared import IGNORED_DIRS, _git_root

# Rungs: files
# =================================================================================================


async def _fd_files(params: SearchParams, scope: Path, cwd: Path) -> Outcome | None:
    fd = shared._which("fd")
    if fd is None:
        return None
    # `--glob` is a *flag* in fd, and the pattern is one positional argument:
    # a second one is read as another search path. So the globs are unioned
    # here, one run each, instead of being handed over as a list fd cannot take.
    args = [fd, "--type", "f", "--color", "never", "--glob"]
    if params.no_ignore:
        args.append("--unrestricted")
    else:
        # Hidden entries included, one --exclude per build/VCS dir (fd takes a
        # glob per flag; no brace-syntax dependency).
        args.append("--hidden")
        for name in sorted(IGNORED_DIRS):
            args += ["--exclude", name]
    if params.case_sensitive:
        args.append("--case-sensitive")
    globs = _name_globs(params) or [""]
    found: set[str] = set()
    for want in globs:
        run = await _run([*args, "--", *([want] if want else []), "."], scope)
        if run.timed_out:
            return Outcome(backend="fd", timed_out=True)
        if run.failed:
            return None
        for row in _text(run.out).splitlines():
            if row.strip():
                found.add(_rel(scope / row.removeprefix("./"), cwd))
    return _trim(params, Outcome(files=sorted(found), backend="fd"))


async def _rg_files(params: SearchParams, scope: Path, cwd: Path) -> Outcome | None:
    rg = shared._which("rg")
    if rg is None:
        return None
    args = [rg, "--files", "--color", "never"]
    for want in _name_globs(params):
        args += ["--glob", want]
    if params.no_ignore:
        args.append("--no-ignore")
    else:
        args += ["--hidden", "--glob", _ignore_glob(params)]
    run = await _run([*args, "."], scope)
    if run.timed_out:
        return Outcome(backend="rg --files", timed_out=True)
    if run.failed:
        return None
    files = [
        _rel(scope / row.removeprefix("./"), cwd)
        for row in _text(run.out).splitlines()
        if row.strip()
    ]
    return _trim(params, Outcome(files=sorted(files), backend="rg --files"))


async def _files_ladder(params: SearchParams, scope: Path, cwd: Path) -> Outcome:
    for rung in (_fd_files, _rg_files):
        outcome = await rung(params, scope, cwd)
        if outcome is not None:
            return outcome
    backend = "git files" if _git_root(scope) is not None else "python"
    files = [_rel(path, cwd) for path in _candidates(scope, params)]
    return _trim(params, Outcome(files=sorted(files), backend=backend))
