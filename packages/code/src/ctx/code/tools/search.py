"""The search tool: find text or files in one call, fast, on any machine.

The reason this exists as a tool rather than a bash command is the ladder:

    ripgrep  ->  git grep -E  ->  git ls-files | xargs grep  ->  Python

Each rung is a fallback for the rung above, and the last rung is Python itself,
which means the tool can never be *unavailable*: on a machine with nothing
installed it still answers, just slower. That is the whole point -- the model
should not have to know what is installed before it can look for something.

Two rules keep it honest:

* the pattern is a regex, so ``a|b|c`` works on every rung. ``git grep`` speaks
  BRE by default where ``|`` is a literal, so the rung must pass ``-E`` or it
  answers "no matches" for a pattern that matches. That flag is not cosmetic.
* an empty result says what it searched, not just that it found nothing.
"""

from __future__ import annotations

import asyncio
import fnmatch
import json
import os
import re
import shutil
import subprocess
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from ctx.agent.tools.base import BaseTool
from ctx.protocol.types import ToolResult

#: What the model asks for, and the most it may ask for.
DEFAULT_RESULTS = 50
MAX_RESULTS = 200

#: A search that has not finished in this long is a search with the wrong scope.
TIMEOUT_SECONDS = 20.0
_EXIT_POLL_SECONDS = 0.02
#: The exit poll starts fast and backs off: a backend that exits in ms is
#: noticed in ms, while a long one costs almost nothing to watch.
_EXIT_POLL_MIN_SECONDS = 0.001

#: Longest hit text kept per line: a minified blob or a base64 image must not
#: ride into context. A clipped line says so, so the model knows to `read` it.
MAX_HIT_TEXT = 400

#: Past this many matches the Python rung stops counting. The number reported
#: is then a lower bound (rendered with a ``+``), instead of pretending the
#: limit+1 hits it gave up at are all there is.
COUNT_CAP = MAX_RESULTS * 10

#: Enough for any real answer; a cap so a runaway pattern cannot eat memory.
MAX_OUTPUT_BYTES = 8 * 1024 * 1024

#: Directories no one means when they say "search this repo".
IGNORED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        ".env",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        ".tox",
        ".nox",
        ".cache",
        "dist",
        "build",
        "target",
        ".next",
        ".nuxt",
        ".turbo",
        "coverage",
        "htmlcov",
        ".idea",
        ".vscode",
    }
)

#: Roots where "search everything" is not a search, it is a hang.
WIDE_ROOTS = frozenset(
    {
        "/",
        "/home",
        "/Users",
        "/usr",
        "/etc",
        "/var",
        "/opt",
        "/root",
        "/mnt",
        "/media",
        "/srv",
        "/Volumes",
        "/System",
        "/Library",
    }
)

#: What models call the pattern, and the path.
_PATTERN_ALIASES = ("pattern", "query", "regex", "search", "text", "word", "expression")
_PATH_ALIASES = ("path", "dir", "directory", "root", "root_dir", "cwd", "in", "folder")
_GLOB_ALIASES = ("glob", "include", "file_pattern", "file_glob", "files", "extension", "ext")

_BINARY = re.compile(rb"\x00")


def _first_str(data: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _ext_alias_glob(value: str) -> str:
    """``ext: py`` / ``ext: py,md`` mean ``*.py`` / ``*.{py,md}``.

    A bare word is an extension, not a file name: passing ``py`` to rg as
    ``--glob py`` matches a file literally called ``py`` and silently answers
    nothing for a model that asked for Python files.
    """
    items = [item.strip().lstrip(".") for item in value.split(",") if item.strip()]
    if not items:
        return value
    globs = [item if any(ch in item for ch in "*?[") else f"*.{item}" for item in items]
    if len(globs) == 1:
        return globs[0]
    if all(glob.startswith("*.") and not any(ch in glob[2:] for ch in "*?[{,") for glob in globs):
        return "*.{" + ",".join(glob[2:] for glob in globs) + "}"
    return globs[0]


def _which(name: str) -> str | None:
    """Separate so a test can take a tool away without touching PATH."""
    return shutil.which(name)


_GIT_ROOTS: dict[str, Path | None] = {}


def _git_root(path: Path) -> Path | None:
    """The work tree containing `path`, if any. Cached: one fork per directory."""
    key = str(path)
    if key in _GIT_ROOTS:
        return _GIT_ROOTS[key]
    root: Path | None = None
    git = shutil.which("git")
    if git is not None:
        try:
            done = subprocess.run(
                [git, "-C", str(path), "rev-parse", "--show-toplevel"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if done.returncode == 0 and done.stdout.strip():
                root = Path(done.stdout.strip())
        except Exception:  # noqa: BLE001
            root = None
    _GIT_ROOTS[key] = root
    return root


class SearchParams(BaseModel):
    """One pattern, one scope. Two modes: find text, or find files."""

    pattern: str | list[str] = Field(
        default="",
        description=(
            "Search regex in content mode; filename glob in files mode; code in ast mode "
            "(`$X` = one node, `$$$X` = many). A list runs each pattern; in content mode "
            "`a|b` is regex OR."
        ),
    )

    mode: Literal["content", "files", "ast"] = Field(
        default="content",
        description="content searches text; files finds paths; ast matches code structure.",
    )
    path: str = Field(default="", description="Where to search; defaults to the cwd")
    glob: str = Field(default="", description="Only files matching this glob, e.g. `*.py`")
    literal: bool = Field(default=False, description="Plain text, not a regex")

    @model_validator(mode="before")
    @classmethod
    def _accept_aliases(cls, value: Any) -> Any:
        """Models name `pattern`/`path`/`glob` differently; take them all."""
        if not isinstance(value, dict):
            return value
        out = dict(value)
        if not out.get("pattern") and isinstance(out.get("patterns"), list):
            # The field used to be called `patterns`; a model that learnt that
            # name should not get "give a pattern" back.
            out["pattern"] = [
                part.strip() for part in out["patterns"] if isinstance(part, str) and part.strip()
            ]
        if not out.get("pattern"):
            found = _first_str(out, _PATTERN_ALIASES)
            if found:
                out["pattern"] = found
        if not out.get("path"):
            found = _first_str(out, _PATH_ALIASES)
            if found:
                out["path"] = found
        if not out.get("glob"):
            for key in _GLOB_ALIASES:
                value = out.get(key)
                if isinstance(value, str) and value.strip():
                    out["glob"] = (
                        _ext_alias_glob(value.strip())
                        if key in ("extension", "ext")
                        else value.strip()
                    )
                    break
        if out.get("mode") in (None, ""):
            out["mode"] = "content"
        return out

    @field_validator("pattern", mode="before")
    @classmethod
    def _plain_pattern(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [v.strip() if isinstance(v, str) else v for v in value]
        return value.strip() if isinstance(value, str) else value

    @field_validator("path", "glob", mode="before")
    @classmethod
    def _plain(cls, value: Any) -> str:
        return value.strip() if isinstance(value, str) else ""

    @field_validator("mode", mode="before")
    @classmethod
    def _mode(cls, value: Any) -> str:
        flat = str(value or "content").strip().lower()
        if flat in ("file", "files", "paths", "path", "list", "name"):
            return "files"
        if flat in ("ast", "ast-grep", "structural", "syntax", "code"):
            return "ast"
        return "content"

    def pattern_list(self) -> list[str]:
        raw = self.pattern
        items = raw if isinstance(raw, list) else ([raw] if raw else [])
        # Only strings: a list with a null in it is not a pattern called "None".
        return [item.strip() for item in items if isinstance(item, str) and item.strip()]

    def literal_single(self) -> bool:
        """`-F` takes one string. An escaped union is already exact as a regex,
        so passing `--fixed-strings` for several items searches for the literal
        text `a|b` and answers "no matches" -- wrong, and instantly."""
        return self.literal and len(self.pattern_list()) < 2

    def query(self) -> str:
        """The pattern actually searched for: literals escaped and joined."""
        items = self.pattern_list()
        if not items:
            return ""
        source = re.escape if self.literal else (lambda item: item)
        return "|".join(source(item) for item in items)

    def scope(self) -> Path:
        return Path(self.path).expanduser() if self.path else Path.cwd()

    @property
    def case_sensitive(self) -> bool:
        return False

    @property
    def no_ignore(self) -> bool:
        return False

    def limit(self) -> int:
        return DEFAULT_RESULTS

    def context(self) -> int:
        return 0

    def alternatives(self) -> list[str]:
        """The top-level alternatives of the pattern, or [] if it is one thing.

        Only a clean ``a|b`` splits: a ``|`` inside ``(…)`` or ``[…]`` is not
        something the user is asking to be counted separately. In ast mode the
        pattern is code, where ``|`` is a bitwise-or operator, not a union.
        """
        if self.mode == "ast":
            return []
        if isinstance(self.pattern, list):
            items = self.pattern_list()
            return items if len(items) > 1 else []
        pattern = self.query()
        if self.literal or not pattern:
            if "|" in pattern and self.literal:
                return [part for part in pattern.split("|") if part]
            return []
        parts: list[str] = []
        depth = 0
        current: list[str] = []
        escaped = False
        for char in pattern:
            if escaped:
                current.append(char)
                escaped = False
                continue
            if char == "\\":
                current.append(char)
                escaped = True
                continue
            if char in "([":
                depth += 1
            elif char in ")]":
                depth = max(0, depth - 1)
            elif char == "|" and depth == 0:
                parts.append("".join(current))
                current = []
                continue
            current.append(char)
        parts.append("".join(current))
        if len(parts) < 2 or any(not part for part in parts):
            return []
        for part in parts:
            try:
                re.compile(part)
            except re.error:
                return []
        return parts


@dataclass
class Hit:
    path: str
    line: int = 0
    text: str = ""


@dataclass
class Outcome:
    """What one rung of the ladder managed to find."""

    hits: list[Hit] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    backend: str = ""
    #: Hits the rung produced, before the cap: `+N more` needs the real number.
    total: int = 0
    scanned: int = 0
    truncated: bool = False
    counts: dict[str, int] = field(default_factory=dict)
    error: str = ""
    timed_out: bool = False
    #: The backend produced more than MAX_OUTPUT_BYTES and was killed: what is
    #: here is real, just incomplete.
    byte_capped: bool = False
    #: ``total`` is a lower bound (work stopped before the end), rendered ``N+``.
    total_at_least: bool = False

    def empty(self) -> bool:
        return not self.hits and not self.files


@dataclass
class Run:
    """One child process, and why it stopped."""

    out: bytes = b""
    err: str = ""
    code: int = 0
    timed_out: bool = False
    #: The byte cap stopped it before the deadline, so a non-zero exit is ours.
    capped: bool = False

    @property
    def failed(self) -> bool:
        return self.timed_out or self.code not in (0, 1)


async def _run(argv: list[str], cwd: Path, timeout: float = TIMEOUT_SECONDS) -> Run:
    """Run one backend, bounded in time and bytes.

    The exit code is polled rather than awaited with `communicate()`: a backend
    that spawns a child which inherits the pipe would otherwise hold the call
    open for the whole timeout after the answer was already complete.
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
    except (FileNotFoundError, PermissionError, OSError) as exc:
        return Run(err=str(exc), code=127)

    chunks: list[bytes] = []
    size = 0
    capped = False

    async def drain() -> None:
        nonlocal size, capped
        assert proc.stdout is not None
        while True:
            try:
                chunk = await proc.stdout.read(1 << 16)
            except (asyncio.LimitOverrunError, ValueError):
                continue
            if not chunk:
                return
            chunks.append(chunk)
            size += len(chunk)
            if size > MAX_OUTPUT_BYTES:
                # Returning here left the backend writing into a pipe nobody
                # read, so it blocked until the deadline and the rung answered
                # "timed out" with no hits -- losing 8 MB of real matches.
                capped = True
                _kill(proc)
                return

    async def drain_err() -> str:
        assert proc.stderr is not None
        try:
            data = await asyncio.wait_for(proc.stderr.read(8192), timeout)
        except (TimeoutError, asyncio.LimitOverrunError, ValueError):
            return ""
        return data.decode("utf-8", "replace")

    reader = asyncio.create_task(drain())
    err_reader = asyncio.create_task(drain_err())

    timed_out = False
    deadline = time.monotonic() + timeout
    delay = _EXIT_POLL_MIN_SECONDS
    while proc.returncode is None:
        if time.monotonic() >= deadline:
            timed_out = True
            _kill(proc)
            break
        await asyncio.sleep(delay)
        delay = min(delay * 2, _EXIT_POLL_SECONDS)

    with_grace = 0.3
    for task in (reader, err_reader):
        try:
            await asyncio.wait_for(asyncio.shield(task), with_grace)
        except (TimeoutError, asyncio.CancelledError):
            task.cancel()

    err_text = ""
    if err_reader.done():
        with suppress(Exception):
            err_text = err_reader.result()
    return Run(
        out=b"".join(chunks),
        err=err_text,
        code=proc.returncode if proc.returncode is not None else -1,
        timed_out=timed_out,
        capped=capped,
    )


def _kill(proc: asyncio.subprocess.Process) -> None:
    """Kill the whole group: a backend may have children of its own."""
    if proc.returncode is not None:
        return
    try:
        os.killpg(proc.pid, 9)
    except (ProcessLookupError, PermissionError, OSError):
        with suppress(ProcessLookupError):
            proc.kill()


def _text(data: bytes) -> str:
    return data.decode("utf-8", "replace")


def _whole_lines(text: str, capped: bool) -> str:
    """Drop the half-written last line a killed backend left behind."""
    if not capped:
        return text
    end = text.rfind("\n")
    return text[: end + 1] if end >= 0 else ""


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
    wide = resolved in WIDE_ROOTS or resolved == str(Path.home())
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


def _name_globs(params: SearchParams) -> list[str]:
    """Files mode name filter(s): `footer` should find footer.py.

    Content mode is different: there `glob` is ripgrep's `--glob`, so it is
    passed through untouched -- padding `tests` into `*tests*` here would make
    the Python rung disagree with the rg rung about the same call.
    """
    if params.mode != "files":
        return [params.glob] if params.glob else []
    wants = params.pattern_list() or ([params.glob] if params.glob else [])
    return [want if any(char in want for char in "*?[") else f"*{want}*" for want in wants]


def _wanted(name: str, params: SearchParams) -> bool:
    """The name filter, in one place so every rung agrees on it."""
    globs = _name_globs(params)
    if not globs:
        return True
    return any(fnmatch.fnmatch(name, glob) for glob in globs)


def _walk(scope: Path, params: SearchParams) -> list[Path]:
    """The floor: every rung above may be missing, `os.scandir` is always there."""
    files: list[Path] = []
    skip = frozenset() if params.no_ignore else IGNORED_DIRS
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
                    if entry.name not in skip:
                        stack.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=False) and _wanted(entry.name, params):
                    files.append(Path(entry.path))
            except OSError:
                continue
    return files


def _candidates(scope: Path, params: SearchParams) -> list[Path]:
    files = _git_files(scope) if not params.no_ignore else None
    if files is None:
        return _walk(scope, params)
    return [
        path
        for path in files
        if _wanted(path.name, params) and (params.no_ignore or not _is_ignored(path, scope))
    ]


# =================================================================================================
# Rungs: content
# =================================================================================================


def _rg_args(params: SearchParams) -> list[str]:
    rg = _which("rg")
    if rg is None:
        return []
    # ``--hidden``: dotfiles and dot-directories (.github, .gitignore, …) are
    # ordinary search targets for an agent, and without it the rg rung
    # silently disagreed with the Python floor about the same query. The
    # exclusion glob below keeps .git/.venv out.
    args = [rg, "--line-number", "--no-heading", "--color=never", "--no-messages", "--hidden"]
    if params.literal_single():
        args.append("--fixed-strings")
    if not params.case_sensitive:
        args.append("--ignore-case")
    if params.no_ignore:
        args.append("--no-ignore")
    if params.glob:
        args += ["--glob", params.glob]
    if not params.no_ignore:
        args += ["--glob", _ignore_glob(params)]
    if params.context():
        args += ["--context", str(params.context())]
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
    git = _which("git")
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
    if not params.case_sensitive:
        args.append("--ignore-case")
    excludes = [] if params.no_ignore else [f":(exclude){name}" for name in sorted(IGNORED_DIRS)]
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
    flags = 0 if params.case_sensitive else re.IGNORECASE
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
    limit = params.limit()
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
    limit = params.limit() if limit is None else limit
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
    flags = 0 if params.case_sensitive else re.IGNORECASE
    outcome.counts = {
        alternative: sum(1 for hit in outcome.hits if re.search(alternative, hit.text, flags))
        for alternative in alternatives
    }


# =================================================================================================
# Rungs: files
# =================================================================================================


async def _fd_files(params: SearchParams, scope: Path, cwd: Path) -> Outcome | None:
    fd = _which("fd")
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
    rg = _which("rg")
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
    found = _which("ast-grep")
    if found is None:
        sg = _which("sg")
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
    cap = params.limit()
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


# =================================================================================================
# Rendering
# =================================================================================================


def _ms(elapsed: float) -> str:
    return f"{round(elapsed * 1000)}ms" if elapsed < 1 else f"{elapsed:.1f}s"


def _files_word(count: int) -> str:
    return f"{count} file" if count == 1 else f"{count} files"


def _pattern_label(params: SearchParams) -> str:
    # `a|b` is the union in content mode; in files/ast mode these are names or
    # separate patterns, so a comma-word list reads as one.
    label = (", " if params.mode in ("files", "ast") else "|").join(params.pattern_list())
    return label if len(label) <= 80 else label[:77] + "..."


def _result(params: SearchParams, outcome: Outcome, elapsed: float) -> ToolResult:
    pattern = _pattern_label(params)
    scope = _rel(params.scope(), Path.cwd()) or "."
    base: dict[str, Any] = {
        "mode": params.mode,
        "pattern": pattern,
        "glob": params.glob,
        "scope": scope,
        "backend": outcome.backend,
        "scanned": outcome.scanned,
        "truncated": outcome.truncated,
        "byte_capped": outcome.byte_capped,
        "counts": [[key, value] for key, value in outcome.counts.items()],
        "elapsed": round(elapsed, 3),
    }
    rows = [{"path": hit.path, "line": hit.line, "text": hit.text} for hit in outcome.hits[:40]]
    total = outcome.total or (len(outcome.files) if params.mode == "files" else len(outcome.hits))
    shown = len(rows) if params.mode != "files" else min(len(outcome.files), 40)
    ui_data = {**base, "rows": rows, "files": outcome.files[:40], "total": total, "shown": shown}

    if outcome.error:
        return ToolResult(
            success=False,
            result=f"Search failed: {outcome.error}",
            ui_summary=f"Couldn't search {pattern}",
            ui_data={**ui_data, "error": outcome.error},
        )
    if outcome.timed_out:
        partial = f", {len(outcome.hits)} found first" if outcome.hits else ""
        return ToolResult(
            success=False,
            result=(
                f"Search timed out after {TIMEOUT_SECONDS:.0f}s{partial} · "
                f"narrow the path or add a glob"
            ),
            ui_summary=f"Timed out after {TIMEOUT_SECONDS:.0f}s",
            ui_data={**ui_data, "error": "timed out"},
        )

    if params.mode == "files":
        shown = len(outcome.files)
        total = outcome.total or shown
        summary = (
            f"{shown} of {_files_word(total)} · {_ms(elapsed)}"
            if total > shown
            else f"{_files_word(total)} · {_ms(elapsed)}"
        )
        if not total:
            hint = " Give a path, a glob, or a wider pattern."
            ui_summary = f"No files in {outcome.scanned} scanned"
            return ToolResult(
                success=True,
                result=(
                    f"No files matching {pattern!r} in {_files_word(outcome.scanned)} · "
                    f"{outcome.backend}.{hint}"
                ),
                ui_summary=ui_summary,
                ui_data=ui_data,
            )
        body = "\n".join(outcome.files)
        if outcome.truncated:
            body += f"\n… showing {shown} of {total}; narrow the pattern or add a glob."
        if outcome.byte_capped:
            body += "\n… output passed the byte cap; narrow the scope or add a glob."
        return ToolResult(
            success=True,
            result=(f"{_files_word(shown)} matching {pattern!r} · {outcome.backend}\n{body}"),
            ui_summary=summary,
            ui_data=ui_data,
        )

    total = len(outcome.hits)
    found = outcome.total or total
    at_least = "+" if outcome.total_at_least else ""
    file_count = len(dict.fromkeys(hit.path for hit in outcome.hits))
    if not total:
        # A file scope scans no files, so it is named instead of counted, and
        # ignore rules have nothing to do with it.
        single = params.scope().is_file()
        where = params.scope().name if single else _files_word(outcome.scanned)
        hint = ""
        if not params.no_ignore and not single:
            # No "pass no_ignore=true": that field is deliberately not in the
            # schema (see SearchParams), so a hint naming it is a dead end.
            hint = " Ignored files were skipped."
        return ToolResult(
            success=True,
            result=f"No matches for {pattern!r} in {where} · {outcome.backend}.{hint}",
            ui_summary=f"No matches in {where}",
            ui_data=ui_data,
        )
    lines = [f"{hit.path}:{hit.line}:{hit.text}" for hit in outcome.hits]
    if outcome.counts:
        counts = " · ".join(f"{key} {value}" for key, value in outcome.counts.items())
        lines.insert(0, counts)
    if outcome.truncated:
        lines.append(
            f"… showing {total} of {found}{at_least} matches; narrow the pattern or add a glob."
        )
    if outcome.byte_capped:
        lines.append("… output passed the byte cap; narrow the pattern or add a glob.")
    lines.insert(
        0,
        (
            f"{total} match{'es' if total != 1 else ''} in "
            f"{_files_word(file_count)} · {outcome.backend}"
        ),
    )
    plural = "es" if total != 1 else ""
    summary = f"{total} match{plural} in {_files_word(file_count)} · {_ms(elapsed)}"
    return ToolResult(success=True, result="\n".join(lines), ui_summary=summary, ui_data=ui_data)


def _failed(params: SearchParams, message: str) -> ToolResult:
    return ToolResult(
        success=False,
        result=f"Search failed: {message}",
        ui_summary=message,
        ui_data={"mode": params.mode, "pattern": _pattern_label(params), "error": message},
    )


class SearchTool(BaseTool[SearchParams]):
    name = "search"
    params = SearchParams
    prompt_guidelines = (
        "Use `search` for text (mode='content') and filenames (mode='files'); "
        "never grep/rg/find in `bash`.",
    )
    description = (
        "Search file text or find filenames. Set mode='content' for regex text search; "
        "mode='files' for filename globs. Use a list for multiple patterns. "
        "Use instead of grep/rg/find in bash."
    )
    mutating = False
    parallel_safe = True

    def format_call(self, params: SearchParams) -> str:
        pattern = _pattern_label(params)
        if params.mode == "files":
            return f"files {pattern}"
        return pattern

    async def execute(
        self, params: SearchParams, cancel_event: asyncio.Event | None = None
    ) -> ToolResult:
        started = time.monotonic()
        if cancel_event is not None and cancel_event.is_set():
            return ToolResult(success=False, result="Search cancelled.", ui_summary="Cancelled")
        if not params.query().strip():
            return _failed(params, "give a pattern")
        scope = params.scope()
        refusal = _refusal(scope, params)
        if refusal:
            return _failed(params, refusal)
        if not scope.exists():
            return _failed(params, f"no such path: {params.path or scope}")
        cwd = Path.cwd()

        if params.mode == "ast":
            outcome = await _ast_ladder(params, scope, cwd)
        elif scope.is_file():
            outcome = (
                _scan(params, [scope], cwd, "python")
                if params.mode == "content"
                else Outcome(files=[_rel(scope, cwd)], backend="path")
            )
        elif params.mode == "files":
            outcome = await _files_ladder(params, scope, cwd)
        else:
            outcome = await _content_ladder(params, scope, cwd)
        return _result(params, outcome, time.monotonic() - started)
