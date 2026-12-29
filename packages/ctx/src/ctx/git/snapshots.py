"""Content-addressed workspace snapshots in a private git store.

Each workspace keeps its own bare-style git directory under ctx's config
directory. A capture stages the whole worktree into that store's index (so
gitignore rules in the worktree still decide what is tracked) and writes a
tree object; the tree id names the file contents at that moment. Restoring a
path checks it out of a tree, and a path missing from that tree is removed.

The user's own repository is never written to: the store has its own git
directory, index and object database.

Objects would accumulate forever because snapshot trees have no refs, so a
capture every so often prunes old trees: only the last ``SNAPSHOT_KEEP_DAYS``
days' trees (and always the most recent ``SNAPSHOT_KEEP_RECENT``) stay, and
loose objects unreachable from them are deleted. Workspace stores that have
not been used in ``SNAPSHOT_WORKSPACE_MAX_AGE_DAYS`` are removed entirely.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import shutil
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path

from ctx.core import paths

log = logging.getLogger("git.snapshots")

#: Seconds one git invocation may take before the store gives up on it.
_GIT_TIMEOUT = 60

#: Never snapshot the repository directory itself.
_PATHSPECS = (".", ":(exclude).git", ":(exclude).git/**")

#: Captures younger than this many days are kept.
SNAPSHOT_KEEP_DAYS = 7

#: The newest this many captures are always kept, even if older than the window.
SNAPSHOT_KEEP_RECENT = 50

#: Seconds between automatic prunes.
_PRUNE_INTERVAL = 60 * 60

#: Remove a whole workspace store after this many days without a capture.
SNAPSHOT_WORKSPACE_MAX_AGE_DAYS = 30

_INDEX_NAME = "snapshots.json"

_STORES: dict[tuple[str, str], SnapshotStore] = {}


class SnapshotError(RuntimeError):
    pass


def snapshots_enabled() -> bool:
    """Whether the experimental snapshot toggle is on."""
    try:
        from ctx.core.config import get_config

        return bool(get_config().experimental.snapshots)
    except Exception:  # noqa: BLE001 - a broken config must not break a turn
        return False


class SnapshotStore:
    """Tree snapshots of one workspace, kept outside the workspace."""

    def __init__(self, workdir: str | Path) -> None:
        self._workdir = Path(workdir).resolve()
        digest = hashlib.sha256(str(self._workdir).encode()).hexdigest()[:16]
        self._store = paths.get_config_dir() / "snapshots" / digest
        self._git_dir = self._store
        self._ready = False
        self._disabled = False

    @classmethod
    def for_workspace(cls, workdir: str | Path) -> SnapshotStore:
        resolved = str(Path(workdir).resolve())
        key = (resolved, str(paths.get_config_dir()))
        store = _STORES.get(key)
        if store is None:
            store = cls(resolved)
            _STORES[key] = store
        return store

    @property
    def git_dir(self) -> Path:
        return self._git_dir

    def _run(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["GIT_DIR"] = str(self._git_dir)
        env["GIT_WORK_TREE"] = str(self._workdir)
        env["GIT_TERMINAL_PROMPT"] = "0"
        result = subprocess.run(
            ["git", *args],
            cwd=str(self._workdir),
            env=env,
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT,
        )
        if check and result.returncode != 0:
            detail = result.stderr.strip() or result.stdout.strip()
            raise SnapshotError(f"git {' '.join(args)} failed: {detail}")
        return result

    def _ensure(self) -> bool:
        if self._ready:
            return True
        if self._disabled:
            return False
        try:
            if shutil.which("git") is None:
                raise SnapshotError("git is not installed")
            if not (self._git_dir / "HEAD").exists():
                self._git_dir.mkdir(parents=True, exist_ok=True)
                subprocess.run(
                    ["git", "init", "-q", "--bare", str(self._git_dir)],
                    capture_output=True,
                    text=True,
                    timeout=_GIT_TIMEOUT,
                    check=True,
                )
                # The store borrows the workspace as its work tree, so a bare
                # repository's refusal to stage files has to be turned off.
                self._run("config", "core.bare", "false")
            self._ready = True
        except Exception:
            log.warning("disabling snapshots for %s", self._workdir, exc_info=True)
            self._disabled = True
        return self._ready

    def capture(self) -> str | None:
        """Write the worktree's current contents as a tree and return its id."""
        if not self._ensure():
            return None
        try:
            self._run("add", "-A", "--", *_PATHSPECS)
            tree = self._run("write-tree").stdout.strip()
            if tree:
                self._note_capture(tree)
            return tree or None
        except Exception:
            log.warning("snapshot capture failed for %s", self._workdir, exc_info=True)
            return None

    def changed_files(self, start: str, end: str) -> list[str]:
        """Project-relative paths whose contents differ between two captures."""
        if not start or not end or start == end:
            return []
        raw = self._run("diff-tree", "-r", "--name-only", "-z", start, end).stdout
        return [path for path in raw.split("\0") if path]

    def restore(self, files: Mapping[str, str]) -> list[str]:
        """Put each path back to its copy in the given tree.

        A path that does not exist in its tree is removed from the worktree.
        Returns the paths that were handled, in sorted order.
        """
        groups: dict[str, list[str]] = {}
        for path, tree in files.items():
            if not path or path.startswith("/") or ".." in Path(path).parts:
                continue
            groups.setdefault(tree, []).append(path)
        # Validate every tree before touching the worktree: a pruned tree must
        # fail the restore instead of reading as "path absent" and deleting it.
        for tree in groups:
            if self._run("cat-file", "-e", f"{tree}^{{tree}}", check=False).returncode != 0:
                raise SnapshotError(f"snapshot tree {tree} is no longer stored")
        restored: list[str] = []
        for tree, candidates in groups.items():
            present: list[str] = []
            absent: list[str] = []
            for path in candidates:
                probe = self._run("cat-file", "-e", f"{tree}:{path}", check=False)
                (present if probe.returncode == 0 else absent).append(path)
            if present:
                self._run("checkout", tree, "--", *present)
                restored.extend(present)
            for path in absent:
                target = self._workdir / path
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                else:
                    with contextlib.suppress(FileNotFoundError):
                        target.unlink()
                restored.append(path)
        return sorted(restored)

    # -- retention -------------------------------------------------------

    def _load_index(self) -> dict[str, object]:
        try:
            data = json.loads((self._store / _INDEX_NAME).read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
        return {"trees": {}, "last_prune": 0.0}

    def _save_index(self, index: dict[str, object]) -> None:
        with contextlib.suppress(OSError):
            (self._store / _INDEX_NAME).write_text(
                json.dumps(index, sort_keys=True), encoding="utf-8"
            )

    def _note_capture(self, tree: str) -> None:
        if not self._store.is_dir():
            return
        now = time.time()
        index = self._load_index()
        trees = index.get("trees")
        if not isinstance(trees, dict):
            trees = {}
        trees[tree] = now
        index["trees"] = trees
        last_prune = index.get("last_prune")
        if not isinstance(last_prune, (int, float)) or now - last_prune >= _PRUNE_INTERVAL:
            index["last_prune"] = now
            self._prune_trees(index, now)
            self._sweep_stores(now)
        self._save_index(index)
        with contextlib.suppress(OSError):
            (self._store / "last-used").write_text(str(now), encoding="utf-8")

    def prune(self, *, now: float | None = None) -> int:
        """Drop old trees and the objects only they referenced; return objects deleted."""
        if not self._ensure():
            return 0
        current = time.time() if now is None else now
        index = self._load_index()
        removed = self._prune_trees(index, current)
        index["last_prune"] = current
        self._save_index(index)
        self._sweep_stores(current)
        return removed

    def _prune_trees(self, index: dict[str, object], now: float) -> int:
        trees = index.get("trees")
        if not isinstance(trees, dict) or not trees:
            return 0
        cutoff = now - SNAPSHOT_KEEP_DAYS * 86400
        ordered = sorted(
            ((tree, ts) for tree, ts in trees.items() if isinstance(ts, (int, float))),
            key=lambda item: item[1],
            reverse=True,
        )
        keep = {
            tree
            for position, (tree, ts) in enumerate(ordered)
            if ts >= cutoff or position < SNAPSHOT_KEEP_RECENT
        }
        index["trees"] = {tree: ts for tree, ts in ordered if tree in keep}
        if not keep:
            return 0
        reachable: set[str] = set()
        for tree in keep:
            reachable.add(tree)
            listing = self._run("ls-tree", "-r", "-t", tree, check=False)
            if listing.returncode != 0:
                continue
            for line in listing.stdout.splitlines():
                parts = line.split("\t", 1)[0].split()
                if len(parts) >= 3:
                    reachable.add(parts[2])
        removed = 0
        for fanout in (self._git_dir / "objects").iterdir():
            if fanout.is_dir() and len(fanout.name) == 2:
                for obj in fanout.iterdir():
                    if fanout.name + obj.name not in reachable:
                        with contextlib.suppress(OSError):
                            obj.unlink()
                            removed += 1
                with contextlib.suppress(OSError):
                    fanout.rmdir()
        return removed

    def _sweep_stores(self, now: float) -> None:
        root = paths.get_config_dir() / "snapshots"
        cutoff = now - SNAPSHOT_WORKSPACE_MAX_AGE_DAYS * 86400
        try:
            entries = list(root.iterdir())
        except OSError:
            return
        for entry in entries:
            if entry == self._store or not entry.is_dir():
                continue
            if self._last_used(entry) >= cutoff:
                continue
            with contextlib.suppress(OSError):
                shutil.rmtree(entry)

    @staticmethod
    def _last_used(entry: Path) -> float:
        marker = entry / "last-used"
        try:
            return float(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        try:
            return max((p.stat().st_mtime for p in entry.rglob("*")), default=0.0)
        except OSError:
            return 0.0
