"""A small polling watcher that reloads plugins when their files change.

Python ships no portable file watcher, so this compares each plugin's files
(mtime and size) on a timer. That is enough for the reload loop: an edit to a
plugin's entry or one of its sibling modules marks that plugin dirty, and the
host reloads the single row. Files under ``__pycache__`` and ``.git`` are
ignored.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from ctx.plugins.host import PluginHost

_SKIP_DIRS = frozenset({"__pycache__", ".git", ".venv", "node_modules", ".mypy_cache"})

log = logging.getLogger("ctx.plugins.watcher")


@dataclass(frozen=True)
class WatchTarget:
    """One plugin row's files on disk."""

    row_id: str
    path: Path

    def snapshot(self) -> dict[str, tuple[int, int]]:
        if self.path.is_file():
            stat = self.path.stat()
            return {self.path.name: (stat.st_mtime_ns, stat.st_size)}
        files: dict[str, tuple[int, int]] = {}
        for file in sorted(self.path.rglob("*")):
            if not file.is_file():
                continue
            if any(part in _SKIP_DIRS for part in file.parts):
                continue
            try:
                stat = file.stat()
            except OSError:
                continue
            files[file.relative_to(self.path).as_posix()] = (stat.st_mtime_ns, stat.st_size)
        return files


class PluginWatcher:
    """Polls the watched targets and reloads the rows whose files changed."""

    def __init__(
        self,
        host: PluginHost,
        targets: Iterable[WatchTarget],
        *,
        interval: float = 1.0,
        on_change: Callable[[list[str]], None] | None = None,
    ) -> None:
        self.host = host
        self.targets = list(targets)
        self.interval = interval
        self.on_change = on_change
        self._snapshots: dict[str, dict[str, tuple[int, int]]] = {
            target.row_id: target.snapshot() for target in self.targets
        }
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def mark_clean(self) -> None:
        self._snapshots = {target.row_id: target.snapshot() for target in self.targets}

    def poll_once(self) -> list[str]:
        """Reload every target whose files changed; returns the reloaded ids."""
        changed: list[str] = []
        for target in self.targets:
            try:
                snapshot = target.snapshot()
            except OSError:
                continue
            if snapshot == self._snapshots.get(target.row_id):
                continue
            self._snapshots[target.row_id] = snapshot
            changed.append(target.row_id)
        for row_id in changed:
            self.host.reload(row_id)
        if changed and self.on_change is not None:
            self.on_change(changed)
        return changed

    def start(self) -> PluginWatcher:
        if self._thread is not None and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="ctx-plugin-watcher", daemon=True)
        self._thread.start()
        return self

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.poll_once()
            except Exception as exc:  # noqa: BLE001 - a watcher never takes the app down
                log.debug("plugin watcher poll failed: %s", exc)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.interval + 0.5)
            self._thread = None


def watch_targets(plugins: Mapping[str, Path]) -> list[WatchTarget]:
    return [WatchTarget(row_id=name, path=path) for name, path in plugins.items()]


__all__ = ["PluginWatcher", "WatchTarget", "watch_targets"]
