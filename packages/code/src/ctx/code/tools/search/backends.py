"""The content ladder: ripgrep, git grep, a file scan, then Python."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from ctx.code.ignore import IgnoreMatcher

from . import shared
from .params import SearchParams
from .results import Hit, Outcome, _run, _text, _whole_lines
from .shared import (
    _BINARY,
    COUNT_CAP,
    DEFAULT_RESULTS,
    IGNORED_DIRS,
    MAX_HIT_TEXT,
    WIDE_ROOTS,
    _git_root,
)

# =================================================================================================
# Scope
# =================================================================================================


def _ignore_glob(params: SearchParams) -> str:
    """ripgrep and fd speak gitignore, not "build dirs": say it out loud.

    Outside a repo -- or for an untracked `node_modules` -- the ignore rules
    have nothing to say, so a search would descend into 40k vendored files.
    """
    return "!{" + ",".join(sorted(IGNORED_DIRS)) + "}"


def _is_ignored(path: Path, scope: Path) -> bool:
    try:
        parts = Path(os.path.abspath(path)).relative_to(os.path.abspath(scope)).parts[:-1]
    except ValueError:
        parts = path.parts[:-1]
    return any(part in IGNORED_DIRS for part in parts)


def _rel(path: Path, cwd: Path) -> str:
    """``path`` as the model should read it: relative to ``cwd`` when under it.

    Deliberately no ``Path.resolve()``: it stats every component of every hit,
    and a 2,700-hit search spent ~800 ms in ``lstat`` alone (157 ms after this
    change). ``abspath`` only normalizes strings plus one ``getcwd``.
    """
    absolute = Path(os.path.abspath(path))
    base = Path(os.path.abspath(cwd))
    try:
        return str(absolute.relative_to(base))
    except ValueError:
        # Outside the cwd: keep the caller's form (usually absolute) rather
        # than a `../../..` that is worse than the real path.
        return str(path)


def _clip(text: str) -> str:
    """One hit's text, trimmed and marked when it was cut at MAX_HIT_TEXT."""
    text = text.rstrip()
    if len(text) <= MAX_HIT_TEXT:
        return text
    return text[: MAX_HIT_TEXT - 1] + "…"


def _refusal(scope: Path, params: SearchParams) -> str:
    """Refuse the searches that cannot finish, before spending 20s proving it."""
    try:
        resolved = str(scope.resolve())
    except OSError:
        return ""
    wide = (
        resolved in WIDE_ROOTS
        or resolved == str(Path.home())
        or (os.name == "nt" and resolved == str(Path(resolved).anchor))
    )
    named = bool(params.glob) or (params.mode == "files" and bool(params.pattern_list()))
    if wide and not named:
        return f"refusing to search {resolved} · give a path or a glob"
    if not str(scope).strip():
        return "no path"
    return ""


# =================================================================================================
# File lists
# =================================================================================================


def _git_files(scope: Path) -> list[Path] | None:
    """Every tracked or untracked file under `scope`, per git's own ignore rules."""
    root = _git_root(scope)
    git = shutil.which("git")
    if root is None or git is None:
        return None
    done = subprocess.run(
        [git, "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True,
        timeout=15,
    )
    if done.returncode != 0:
        return None
    try:
        prefix = scope.resolve().relative_to(root.resolve())
    except ValueError:
        prefix = Path()
    out: list[Path] = []
    for raw in done.stdout.split(b"\0"):
        if not raw:
            continue
        rel = Path(os.fsdecode(raw))
        if prefix.parts and rel.parts[: len(prefix.parts)] != prefix.parts:
            continue
        out.append(root / rel)
    return out


def _split_glob_union(pattern: str) -> list[str]:
    """Split a glob on top-level ``|`` so ``a|b`` names two files, not one.

    ``|`` inside ``[...]`` or ``{...}`` is literal and is not split.
    """
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    for char in pattern:
        if char in "[{":
            depth += 1
        elif char in "}]":
            depth = max(0, depth - 1)
        elif char == "|" and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    parts.append("".join(current))
    return [part for part in parts if part]


def _name_globs(params: SearchParams) -> list[str]:
    """Files mode name filter(s): `footer` should find footer.py.

    Content mode is different: there `glob` is ripgrep's `--glob`, so it is
    passed through untouched -- padding `tests` into `*tests*` here would make
    the Python rung disagree with the rg rung about the same call.
    """
    if params.mode != "files":
        return [params.glob] if params.glob else []
    wants = params.pattern_list() or ([params.glob] if params.glob else [])
    expanded: list[str] = []
    for want in wants:
        expanded.extend(_split_glob_union(want))
    return [want if any(char in want for char in "*?[") else f"*{want}*" for want in expanded]


def _wanted(name: str, params: SearchParams) -> bool:
    """The name filter, in one place so every rung agrees on it."""
    globs = _name_globs(params)
    if not globs:
        return True
    return any(fnmatch.fnmatch(name, glob) for glob in globs)


def _walk(scope: Path, params: SearchParams) -> list[Path]:
    """The floor: every rung above may be missing, `os.scandir` is always there.

    Without git there is no `ls-files` to ask, so the walk reads the ignore
    files itself: the same `.gitignore`/`.ignore`/`.rgignore` rules the rg rung
    obeys, so the fallback answers the same question as the fast path.
    """
    ignore = IgnoreMatcher(scope, skip_hidden=False)
    files: list[Path] = []
    stack = [scope]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if not ignore.is_ignored(entry.path, is_dir=True):
                        stack.append(Path(entry.path))
                elif (
                    entry.is_file(follow_symlinks=False)
                    and _wanted(entry.name, params)
                    and not ignore.is_ignored(entry.path)
                ):
                    files.append(Path(entry.path))
            except OSError:
                continue
    return files


def _candidates(scope: Path, params: SearchParams) -> list[Path]:
    files = _git_files(scope)
    if files is None:
        return _walk(scope, params)
    return [path for path in files if _wanted(path.name, params) and not _is_ignored(path, scope)]


# =================================================================================================
# Rungs: content
# =================================================================================================


def _rg_args(params: SearchParams) -> list[str]:
    rg = shared._which("rg")
    if rg is None:
        return []
    # ``--hidden``: dotfiles and dot-directories (.github, .gitignore, …) are
    # ordinary search targets for an agent, and without it the rg rung
    # silently disagreed with the Python floor about the same query. The
    # exclusion glob below keeps .git/.venv out.
    args = [rg, "--line-number", "--no-heading", "--color=never", "--no-messages", "--hidden"]
    if params.literal_single():
        args.append("--fixed-strings")
    args.append("--ignore-case")
    if params.glob:
        args += ["--glob", params.glob]
    args += ["--glob", _ignore_glob(params)]
    return args


def _parse_lines(text: str, scope: Path, cwd: Path) -> list[Hit]:
    hits: list[Hit] = []
    for row in text.splitlines():
        if not row or row == "--":
            continue
        parts = row.split(":", 2)
        if len(parts) != 3 or not parts[1].isdigit():
            continue
        hits.append(
            Hit(
                path=_rel(scope / parts[0].removeprefix("./"), cwd),
                line=int(parts[1]),
                text=_clip(parts[2]),
            )
        )
    return hits


async def _rg_search(params: SearchParams, scope: Path, cwd: Path) -> Outcome | None:
    args = _rg_args(params)
    if not args:
        return None
    alternatives = params.alternatives()
    wants_counts = len(alternatives) > 1
    if wants_counts:
        args.append("--json")
    run = await _run([*args, "--", params.query(), "."], scope)
    if run.timed_out:
        return Outcome(backend="rg", timed_out=True)
    if run.failed and not run.capped:
        return None
    text = _whole_lines(_text(run.out), run.capped)
    if wants_counts:
        hits, counts = _parse_json(text, scope, cwd)
    else:
        hits, counts = _parse_lines(text, scope, cwd), {}
    outcome = _trim(params, Outcome(hits=hits, backend="rg", counts=counts))
    outcome.byte_capped = run.capped
    # Killed at the byte cap: more matches existed past what was parsed.
    outcome.total_at_least = run.capped
    return outcome


def _parse_json(text: str, scope: Path, cwd: Path) -> tuple[list[Hit], dict[str, int]]:
    hits: list[Hit] = []
    counts: dict[str, int] = {}
    for row in text.splitlines():
        try:
            event = json.loads(row)
        except ValueError:
            continue
        if event.get("type") != "match":
            continue
        data = event.get("data", {})
        path = (data.get("path") or {}).get("text") or ""
        line = data.get("line_number") or 0
        body = ((data.get("lines") or {}).get("text") or "").rstrip("\n")
        hits.append(
            Hit(path=_rel(scope / path.removeprefix("./"), cwd), line=line, text=_clip(body))
        )
        # One per line, like the row's own "3 matches": a line that says
        # `needle = needle_fn(1)` is one match, not two, and the counts have to
        # add up to the number next to them.
        seen: set[str] = set()
        for submatch in data.get("submatches") or []:
            found = ((submatch.get("match") or {}).get("text") or "").strip()
            if found and found not in seen:
                seen.add(found)
                counts[found] = counts.get(found, 0) + 1
    return hits, counts


async def _git_grep(params: SearchParams, scope: Path, cwd: Path) -> Outcome | None:
    """`git grep`, for machines without ripgrep.

    `-E` is the flag this rung lives or dies by: BRE treats `|` as a literal
    character, so `a|b` would answer "no matches" -- a wrong answer, not a slow
    one. `--untracked` is the other one: without it a file written a minute ago
    is invisible and the answer is again silently wrong.
    """
    git = shared._which("git")
    root = _git_root(scope)
    if git is None or root is None:
        return None
    try:
        prefix = scope.resolve().relative_to(root.resolve())
    except ValueError:
        prefix = Path()
    args = [git, "-C", str(root), "grep", "--line-number", "--color=never", "--untracked"]
    args.append("-F" if params.literal_single() else "-E")
    args.append("-I")
    args.append("--ignore-case")
    excludes = [f":(exclude){name}" for name in sorted(IGNORED_DIRS)]
    pathspec = [str(prefix) if prefix.parts else ".", *excludes]
    args += ["-e", params.query(), "--", *pathspec]
    run = await _run(args, scope)
    if run.timed_out:
        return Outcome(backend="git grep", timed_out=True)
    if run.failed and not run.capped:
        return None
    text = _whole_lines(_text(run.out), run.capped)
    hits = [hit for hit in _parse_lines(text, root, cwd)]
    if params.glob:
        hits = [hit for hit in hits if fnmatch.fnmatch(Path(hit.path).name, params.glob)]
    outcome = _trim(params, Outcome(hits=hits, backend="git grep"))
    outcome.byte_capped = run.capped
    outcome.total_at_least = run.capped
    return outcome


def _scan(params: SearchParams, files: list[Path], cwd: Path, backend: str) -> Outcome:
    """The Python rung: also the third rung, given git's file list."""
    flags = re.IGNORECASE
    if params.literal:
        items = params.pattern_list()
        source = (
            "|".join(re.escape(item) for item in items) if items else re.escape(params.query())
        )
    else:
        source = params.query()
    try:
        regex = re.compile(source, flags)
    except re.error as exc:
        return Outcome(backend=backend, error=f"bad pattern: {exc}")
    hits: list[Hit] = []
    limit = DEFAULT_RESULTS
    counted = 0
    for path in files:
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if _BINARY.search(data[:2048]):
            continue
        text = data.decode("utf-8", "replace")
        for number, line in enumerate(text.splitlines(), 1):
            if regex.search(line):
                counted += 1
                if len(hits) < limit:
                    hits.append(Hit(path=_rel(path, cwd), line=number, text=_clip(line)))
                if counted >= COUNT_CAP:
                    # Keep the answer bounded, but say the number is a floor.
                    return Outcome(
                        hits=hits,
                        backend=backend,
                        truncated=True,
                        total=counted,
                        total_at_least=True,
                    )
    return Outcome(hits=hits, backend=backend, truncated=counted > limit, total=counted)


def _trim(params: SearchParams, outcome: Outcome, limit: int | None = None) -> Outcome:
    limit = DEFAULT_RESULTS if limit is None else limit
    outcome.total = len(outcome.hits) or len(outcome.files)
    if len(outcome.hits) > limit:
        outcome.hits = outcome.hits[:limit]
        outcome.truncated = True
    if len(outcome.files) > limit:
        outcome.files = outcome.files[:limit]
        outcome.truncated = True
    # A stable order: two searches for the same thing read the same way, and the
    # panel groups by path instead of by whichever file the walker met first.
    outcome.hits.sort(key=lambda hit: (hit.path, hit.line))
    return outcome


def _count_alternatives(params: SearchParams, outcome: Outcome) -> None:
    """Count hits per alternative when the backend could not do it for us."""
    alternatives = params.alternatives()
    if len(alternatives) < 2:
        outcome.counts = {}
        return
    if outcome.counts and set(outcome.counts) <= set(alternatives):
        outcome.counts = {
            alternative: outcome.counts.get(alternative, 0) for alternative in alternatives
        }
        return
    flags = re.IGNORECASE
    outcome.counts = {
        alternative: sum(1 for hit in outcome.hits if re.search(alternative, hit.text, flags))
        for alternative in alternatives
    }


# =================================================================================================
