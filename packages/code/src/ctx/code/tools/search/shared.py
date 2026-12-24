"""Constants and small helpers shared by the search ladders."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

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
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            if done.returncode == 0 and done.stdout.strip():
                root = Path(done.stdout.strip())
        except Exception:  # noqa: BLE001
            root = None
    _GIT_ROOTS[key] = root
    return root
