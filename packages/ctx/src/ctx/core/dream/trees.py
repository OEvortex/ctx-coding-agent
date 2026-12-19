"""Reading, validating and writing a harness tree on disk."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .surfaces import _checked_path, _read_text


@dataclass
class FileChange:
    root: Path
    rel: str
    before: str | None
    after: str | None


def tree_changes(root: Path, before: dict[str, str], after: dict[str, str]) -> list[FileChange]:
    paths = sorted(set(before) | set(after))
    return [
        FileChange(root=root, rel=rel, before=before.get(rel), after=after.get(rel))
        for rel in paths
        if before.get(rel) != after.get(rel)
    ]


def _write_atomic(path: Path, content: str | None) -> None:
    if content is None:
        if path.exists():
            path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{hashlib.sha1(content.encode()).hexdigest()[:8]}.tmp")
    mode = path.stat().st_mode if path.exists() else 0o600
    try:
        with open(tmp, "x", encoding="utf-8") as handle:
            handle.write(content)
        tmp.chmod(mode & 0o777)
        tmp.replace(path)
    finally:
        if tmp.exists():
            tmp.unlink()


def save_harness_changes(
    backup_root: Path,
    groups: Sequence[tuple[list[FileChange], str | None]],
    now: datetime | None = None,
) -> None:
    """Back up then write every change; restore applied edits on any failure.

    ``groups`` is ``(changes, backup name)`` pairs; a ``None`` backup name
    skips backing up that group (a git repo's project files are covered by
    its own history).
    """
    stamp = (now or datetime.now(UTC)).isoformat().replace(":", "-").replace(".", "-")
    for changes, backup in groups:
        if not backup:
            continue
        for change in changes:
            if change.before is None:
                continue
            path = _checked_path(backup_root, f"{backup}/{stamp}/{change.rel}")
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "x", encoding="utf-8") as handle:
                handle.write(change.before)
            path.chmod(0o600)
    applied: list[FileChange] = []
    try:
        for changes, _ in groups:
            for change in changes:
                if _read_text(change.root, change.rel) != change.before:
                    raise RuntimeError(f"{change.rel} changed during review. Run /dream again.")
                _write_atomic(_checked_path(change.root, change.rel), change.after)
                applied.append(change)
    except Exception:
        failed: list[str] = []
        for change in reversed(applied):
            try:
                _write_atomic(_checked_path(change.root, change.rel), change.before)
            except Exception:  # noqa: BLE001 - report what could not be restored
                failed.append(change.rel)
        if failed:
            raise RuntimeError(
                "Could not restore " + ", ".join(failed) + ". Check these files."
            ) from None
        raise


# -- digests --------------------------------------------------------------
