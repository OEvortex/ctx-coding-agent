"""Which files under a path the skeleton engine can read.

A directory walk that skips the build and dependency trees and keeps only files whose
extension has a language spec, so an `index` call over a directory never reports on
`.venv` or `node_modules`.
"""

from __future__ import annotations

import os
from pathlib import Path

from .specs import spec_for

SKIP_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
}


def iter_files(targets: list[str], max_files: int | None = None) -> list[Path]:
    found: list[Path] = []
    for target in targets:
        path = Path(target)
        if path.is_dir():
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            batch: list[Path] = []
            _scan(str(path), batch, max_files)
            found.extend(sorted(batch))
        elif spec_for(str(path)):
            found.append(path)
        if max_files and len(found) >= max_files:
            return found[:max_files]
    return found


def _scan(directory: str, found: list[Path], max_files: int | None) -> None:
    with os.scandir(directory) as entries:
        listed = sorted(entries, key=lambda entry: entry.name)
    for entry in listed:
        if max_files and len(found) >= max_files:
            return
        if entry.name in SKIP_DIRS:
            continue
        if entry.is_dir(follow_symlinks=False):
            _scan(entry.path, found, max_files)
        elif spec_for(entry.name) and entry.is_file():
            found.append(Path(entry.path))
