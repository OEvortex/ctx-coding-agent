"""The AST ladder: ast-grep when installed, the Python ast module otherwise."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from . import shared
from .backends import _candidates, _clip, _rel, _trim
from .params import SearchParams
from .results import Hit, Outcome, _run, _text, _whole_lines
from .shared import DEFAULT_RESULTS, MAX_RESULTS

# =================================================================================================
# Rungs: ast
# =================================================================================================

#: Extension -> language name, for per-file inference in ast mode.
_EXT_LANG = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "ts",
    ".tsx": "tsx",
    ".js": "js",
    ".jsx": "jsx",
    ".rs": "rust",
    ".go": "go",
    ".rb": "ruby",
    ".java": "java",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".kt": "kotlin",
    ".swift": "swift",
    ".php": "php",
    ".lua": "lua",
    ".scala": "scala",
    ".sh": "bash",
    ".bash": "bash",
}

#: ast-grep binary, resolved and verified once. `sg` on a Linux PATH is often
#: `newgrp`, so an `sg` only counts when its version says ast-grep.
_AST_GREP: dict[str, str | None] = {}


def _ast_grep_binary() -> str | None:
    if "path" in _AST_GREP:
        return _AST_GREP["path"]
    found = shared._which("ast-grep")
    if found is None:
        sg = shared._which("sg")
        if sg is not None:
            try:
                done = subprocess.run([sg, "--version"], capture_output=True, text=True, timeout=5)
            except Exception:  # noqa: BLE001
                done = None
            if done is not None and "ast-grep" in (done.stdout + done.stderr).lower():
                found = sg
    _AST_GREP["path"] = found
    return found


def _ast_jobs(files: int) -> int:
    """Fork for a big scan; small ones are not worth the pool setup."""
    if files < 32:
        return 1
    return min(4, os.cpu_count() or 1)


def _parse_ast_grep_json(text: str, base: Path, cwd: Path) -> list[Hit]:
    hits: list[Hit] = []
    for row in text.splitlines():
        try:
            event = json.loads(row)
        except ValueError:
            continue
        path = event.get("file") or ""
        line = (event.get("range") or {}).get("start", {}).get("line")
        body = event.get("lines") or event.get("text") or ""
        if not path or line is None:
            continue
        first = body.strip().splitlines()[0] if body.strip() else ""
        # An absolute path survives the join; a relative one is under `base`.
        hits.append(
            Hit(path=_rel(base / path.removeprefix("./"), cwd), line=line + 1, text=_clip(first))
        )
    return hits


async def _ast_grep_hits(
    binary: str, params: SearchParams, lang: str, targets: list[Path], cwd: Path, limit: int
) -> Outcome:
    """One ast-grep language over an explicit file list.

    The files are batched (a repo can name more files than argv allows) and
    run with absolute paths, so the subprocess cwd cannot shift their meaning.
    """
    invocations: list[list[str]] = []
    for pattern in params.pattern_list():
        args = [
            binary,
            "run",
            "--color",
            "never",
            "--json=stream",
            "--pattern",
            pattern,
            "--lang",
            lang,
        ]
        if params.glob:
            args += ["--globs", params.glob]
        for start in range(0, len(targets), 200):
            batch = [str(path.absolute()) for path in targets[start : start + 200]]
            invocations.append([*args, *batch])

    hits: list[Hit] = []
    capped = False
    for argv in invocations:
        run = await _run(argv, cwd)
        if run.timed_out:
            return Outcome(backend="ast-grep", timed_out=True)
        if run.failed and not run.capped:
            detail = run.err.strip().splitlines()[0] if run.err.strip() else f"exit {run.code}"
            return Outcome(backend="ast-grep", error=f"ast-grep failed: {detail}")
        text = _whole_lines(_text(run.out), run.capped)
        hits.extend(_parse_ast_grep_json(text, cwd, cwd))
        capped = capped or run.capped

    seen: set[tuple[str, int, str]] = set()
    unique: list[Hit] = []
    for hit in hits:
        key = (hit.path, hit.line, hit.text)
        if key not in seen:
            seen.add(key)
            unique.append(hit)
    outcome = _trim(params, Outcome(hits=unique, backend="ast-grep"), limit=limit)
    outcome.byte_capped = capped
    outcome.total_at_least = capped
    return outcome


def _python_ast_outcome(params: SearchParams, files: list[Path], cwd: Path) -> Outcome:
    """The built-in rung: pure stdlib, every .py file, no binary needed."""
    from ctx.code.tools import ast_search

    found = ast_search.search_files(
        params.pattern_list(), files, cwd=cwd, max_hits=MAX_RESULTS, jobs=_ast_jobs(len(files))
    )
    return Outcome(
        hits=[Hit(path=hit.path, line=hit.line, text=hit.text) for hit in found.hits],
        backend="python-ast",
        scanned=found.scanned,
        total=found.total,
        truncated=found.truncated,
        error=found.error,
    )


def _combine_ast(params: SearchParams, outcomes: list[Outcome]) -> Outcome:
    """Union per-language results, then apply the caller's limit once."""
    cap = DEFAULT_RESULTS
    hits: list[Hit] = []
    total = scanned = 0
    backends: list[str] = []
    capped = at_least = False
    error = ""
    for outcome in outcomes:
        hits.extend(outcome.hits)
        total += outcome.total or len(outcome.hits)
        scanned += outcome.scanned
        capped = capped or outcome.byte_capped
        at_least = at_least or outcome.total_at_least
        if outcome.backend and outcome.backend not in backends:
            backends.append(outcome.backend)
        error = error or outcome.error
    hits.sort(key=lambda hit: (hit.path, hit.line))
    return Outcome(
        hits=hits[:cap],
        backend="+".join(backends) or "ast",
        total=total,
        scanned=scanned,
        truncated=total > cap,
        byte_capped=capped,
        total_at_least=at_least,
        error=error,
    )


async def _ast_ladder(params: SearchParams, scope: Path, cwd: Path) -> Outcome:
    """Structural search with no language argument.

    Every candidate file is grouped by its extension: Python runs on the
    built-in stdlib engine, the other languages run through ast-grep when it
    is installed.
    """
    if not params.pattern_list():
        return Outcome(backend="ast", error="give a pattern")
    files = [scope] if scope.is_file() else _candidates(scope, params)
    groups: dict[str, list[Path]] = {}
    for path in files:
        language = _EXT_LANG.get(path.suffix)
        if language:
            groups.setdefault(language, []).append(path)
    if not groups:
        return Outcome(backend="ast", error="no source files to search")

    outcomes: list[Outcome] = []
    python_files = groups.pop("python", [])
    if python_files:
        outcomes.append(_python_ast_outcome(params, python_files, cwd))
    if groups:
        binary = _ast_grep_binary()
        if binary is None:
            names = ", ".join(sorted(groups))
            if not any(outcome.hits for outcome in outcomes):
                return Outcome(
                    backend="ast-grep",
                    error=(f"ast mode for {names} needs ast-grep installed (Python is built in)"),
                )
        else:
            for language, paths in sorted(groups.items()):
                outcomes.append(
                    await _ast_grep_hits(binary, params, language, paths, cwd, limit=MAX_RESULTS)
                )
    return _combine_ast(params, outcomes)
