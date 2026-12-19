"""Runtime capability detection: which external binaries are installed."""

from __future__ import annotations

import shutil
from pathlib import Path


def _detect_available_binaries() -> set[str]:
    binaries = {"rg", "fd", "gh"}
    available = set()
    bin_dir = get_config_dir() / "bin"

    for binary in binaries:
        if shutil.which(binary) or (bin_dir / binary).exists():
            available.add(binary)

    return available


def get_config_dir() -> Path:
    from ctx.core.paths import get_config_dir as _get_config_dir

    return _get_config_dir()


AVAILABLE_BINARIES = _detect_available_binaries()


def update_available_binaries() -> None:
    AVAILABLE_BINARIES.clear()
    AVAILABLE_BINARIES.update(_detect_available_binaries())
