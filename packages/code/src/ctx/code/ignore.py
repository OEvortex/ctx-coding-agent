"""Git-compatible ignore rules for the ``@path`` file filter.

The ``@`` menu is a file picker, so it has to agree with git and ripgrep about
what belongs to the project: a vendored tree, a build output or a local
``.env`` is not something to offer as an attachment. ``pathspec`` does the
pattern matching; this module supplies the precedence git applies -- deeper
ignore files win over shallower ones, later lines win over earlier ones, and a
negation can re-include what a parent excluded.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pathspec

#: Ignore files git reads, plus the two ripgrep adds. The @ menu matches rg so
#: a file the search tool refuses to look at is not offered as an attachment.
IGNORE_FILES = (".gitignore", ".ignore", ".rgignore")

#: Version-control metadata: never a file to attach, whatever the rules say.
ALWAYS_SKIP = frozenset({".git", ".hg", ".svn"})

#: Used only when a directory has no ignore rules at all. Without gitignore
#: information these are the trees that are almost never meant.
FALLBACK_SKIP = frozenset(
    {
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        ".tox",
        ".nox",
        "dist",
        "build",
        "target",
        ".next",
        ".nuxt",
        ".turbo",
        "coverage",
        "htmlcov",
    }
)

_SPEC_CACHE: dict[tuple[str, int, int], pathspec.GitIgnoreSpec | None] = {}
_GLOBAL_CACHE: dict[str, pathspec.GitIgnoreSpec | None] = {}
_ROOT_CACHE: dict[str, Path | None] = {}


def _read_spec(path: Path) -> pathspec.GitIgnoreSpec | None:
    """Parse one ignore file, cached on (path, mtime, size).

    The @ menu re-walks on every keystroke, so re-reading and re-compiling the
    same handful of ignore files would be the most expensive part of typing.
    """
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if key in _SPEC_CACHE:
        return _SPEC_CACHE[key]
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    spec = pathspec.GitIgnoreSpec.from_lines(lines) if lines else None
    if len(_SPEC_CACHE) > 512:
        _SPEC_CACHE.clear()
    _SPEC_CACHE[key] = spec
    return spec


def _git_root(path: Path) -> Path | None:
    """The work tree containing ``path``, if any. Cached: one fork per directory."""
    key = str(path)
    if key in _ROOT_CACHE:
        return _ROOT_CACHE[key]
    root: Path | None = None
    try:
        done = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        if done.returncode == 0 and done.stdout.strip():
            root = Path(done.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        root = None
    _ROOT_CACHE[key] = root
    return root


def _global_excludes() -> pathspec.GitIgnoreSpec | None:
    """git's ``core.excludesFile``, or the XDG default when it is unset."""
    if "spec" in _GLOBAL_CACHE:
        return _GLOBAL_CACHE["spec"]
    target = ""
    try:
        done = subprocess.run(
            ["git", "config", "--get", "core.excludesFile"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        if done.returncode == 0:
            target = done.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        target = ""
    if not target:
        config_home = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        target = str(Path(config_home) / "git" / "ignore")
    spec = _read_spec(Path(os.path.expanduser(target))) if target else None
    _GLOBAL_CACHE["spec"] = spec
    return spec


def _info_exclude(repo: Path) -> pathspec.GitIgnoreSpec | None:
    """``.git/info/exclude``: local rules that are never committed."""
    return _read_spec(repo / ".git" / "info" / "exclude")


class IgnoreMatcher:
    """Ignore rules for one walk, evaluated with git's precedence.

    ``skip_hidden`` decides what happens to a directory that has no ignore
    rules at all: the ``@`` menu treats a dot-directory as config and hides it,
    while the search tool deliberately looks inside ``.github`` and friends.
    """

    def __init__(self, root: str | Path, skip_hidden: bool = True) -> None:
        self.root = Path(os.path.abspath(root))
        self.skip_hidden = skip_hidden
        self._repo = _git_root(self.root)
        # Rules above the walk root still apply, so the stack starts at the
        # repo root when there is one and at the walk root otherwise.
        self._start = self._repo or self.root
        self._base: list[tuple[Path, pathspec.GitIgnoreSpec]] = []
        if self._repo is not None:
            for spec in (_global_excludes(), _info_exclude(self._repo)):
                if spec is not None:
                    self._base.append((self._repo, spec))
        self._stack: dict[Path, list[tuple[Path, pathspec.GitIgnoreSpec]]] = {}

    def _rules(self, directory: Path) -> list[tuple[Path, pathspec.GitIgnoreSpec]]:
        """Every ignore file that governs ``directory``, lowest precedence first."""
        directory = Path(os.path.abspath(directory))
        cached = self._stack.get(directory)
        if cached is not None:
            return cached
        if directory == self._start or directory.parent == directory:
            rules = list(self._base)
        else:
            rules = list(self._rules(directory.parent))
        for name in IGNORE_FILES:
            spec = _read_spec(directory / name)
            if spec is not None:
                rules.append((directory, spec))
        self._stack[directory] = rules
        return rules

    def is_ignored(self, path: str | Path, is_dir: bool = False) -> bool:
        path = Path(os.path.abspath(path))
        if path.name in ALWAYS_SKIP:
            return True
        rules = self._rules(path.parent)
        if not rules:
            # No rules to consult: fall back to the trees that are noise
            # everywhere, and -- for the file picker -- to hidden directories,
            # which are usually config rather than something to attach.
            if not is_dir:
                return False
            return path.name in FALLBACK_SKIP or (self.skip_hidden and path.name.startswith("."))
        for base, spec in reversed(rules):
            try:
                rel = path.relative_to(base)
            except ValueError:
                continue
            # A trailing slash is how git says "this is a directory", and it is
            # what makes a `build/` pattern match the directory itself.
            probe = rel.as_posix() + ("/" if is_dir else "")
            result = spec.check_file(probe)
            if result.include is not None:
                return result.include
        return False
