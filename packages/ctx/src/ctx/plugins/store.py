"""Where installed plugins live, and which of them are turned on.

Each profile keeps one small JSON file recording the plugins its user installed
or switched off. The file is the source of truth for "on" and "off" (the same
thing Pi keeps in its own config), and each record names the source it came
from so ``plugin update`` and ``plugin sources`` can answer without re-reading
the tree.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ctx.core import paths as _paths
from ctx.plugins.profile import DEFAULT_PROFILE, profile_dir

PLUGINS_FILENAME = "plugins.json"
PLUGINS_DIRNAME = "plugins"


@dataclass(frozen=True)
class PluginRecord:
    """What the profile remembers about one plugin between runs."""

    name: str
    source: str = ""
    version: str = ""
    path: str = ""
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "version": self.version,
            "path": self.path,
            "enabled": self.enabled,
        }

    @classmethod
    def from_dict(cls, name: str, data: dict[str, Any]) -> "PluginRecord":
        return cls(
            name=name,
            source=str(data.get("source", "")),
            version=str(data.get("version", "")),
            path=str(data.get("path", "")),
            enabled=bool(data.get("enabled", True)),
        )


def plugins_dir() -> Path:
    """The shared plugin root under the ctx home."""
    return _paths.get_config_dir() / PLUGINS_DIRNAME


def profile_plugins_dir(profile: str = DEFAULT_PROFILE) -> Path:
    return profile_dir(profile) / PLUGINS_DIRNAME


def plugins_file(profile: str = DEFAULT_PROFILE) -> Path:
    return profile_dir(profile) / PLUGINS_FILENAME


class PluginStore:
    """The per-profile on/off and source records for installed plugins."""

    def __init__(self, profile: str = DEFAULT_PROFILE) -> None:
        self.profile = profile
        self._records: dict[str, PluginRecord] = {}
        self._loaded = False

    def _read(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        path = plugins_file(self.profile)
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        raw = data.get("plugins", {}) if isinstance(data, dict) else {}
        if not isinstance(raw, dict):
            return
        for name, record in raw.items():
            if isinstance(record, dict):
                self._records[str(name)] = PluginRecord.from_dict(str(name), record)

    def _write(self) -> None:
        path = plugins_file(self.profile)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"plugins": {name: record.to_dict() for name, record in self._records.items()}}
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def records(self) -> dict[str, PluginRecord]:
        self._read()
        return dict(self._records)

    def get(self, name: str) -> PluginRecord | None:
        self._read()
        return self._records.get(name)

    def enabled(self, name: str, *, default: bool = True) -> bool:
        record = self.get(name)
        return record.enabled if record is not None else default

    def is_known(self, name: str) -> bool:
        self._read()
        return name in self._records

    def put(self, record: PluginRecord) -> None:
        self._read()
        self._records[record.name] = record
        self._write()

    def remove(self, name: str) -> bool:
        self._read()
        existed = self._records.pop(name, None) is not None
        if existed:
            self._write()
        return existed

    def set_enabled(self, name: str, enabled: bool) -> None:
        self._read()
        record = self._records.get(name) or PluginRecord(name=name)
        self._records[name] = PluginRecord(
            name=record.name,
            source=record.source,
            version=record.version,
            path=record.path,
            enabled=enabled,
        )
        self._write()


__all__ = [
    "PLUGINS_DIRNAME",
    "PLUGINS_FILENAME",
    "PluginRecord",
    "PluginStore",
    "plugins_dir",
    "plugins_file",
    "profile_plugins_dir",
]