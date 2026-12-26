"""Plugin manifests and plugin names, following the model a plugin root uses.

A plugin is a folder (or a single file) somewhere under one of the plugin roots.
Its identity is its path inside the root, not the ``name`` a package declares:
``notes``, ``acme-suite/polls``, ``@acme/polls``. The manifest is the small
``ctx.plugin.json`` at the top of a plugin folder:

    {
      "name": "acme-suite/polls",
      "version": "0.1.0",
      "description": "Polls for a team",
      "entry": "plugin.py",
      "requires": ">=2.0.0,<3.0.0"
    }

Only ``name`` is required; everything else has a default. ``requires`` is a PEP
440 specifier for the running ctx version, the same contract the installer
already gates on.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ctx.plugins.errors import PluginError

#: The manifest file at the top of a plugin folder.
PLUGIN_MANIFEST = "ctx.plugin.json"

#: The file a plugin folder falls back to when it has no manifest.
DEFAULT_ENTRY = "plugin.py"

#: A single-file plugin is named ``<name>.plugin.py`` at the top of a root.
SINGLE_FILE_SUFFIX = ".plugin.py"

_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$|^@[A-Za-z0-9][A-Za-z0-9._-]*$")


class ManifestError(PluginError):
    """A ``ctx.plugin.json`` is unreadable or violates the contract."""


def is_plugin_name(name: str) -> bool:
    """Whether ``name`` is a plugin name in the app's naming rules.

    Segments are separated by ``/``. The first segment may be a scope
    (``@acme``); every segment is letters, digits, ``.``, ``_`` and ``-`` and
    starts with a letter or digit.
    """
    if not name or name != name.strip() or name.endswith("/"):
        return False
    segments = name.split("/")
    return all(_SEGMENT.match(segment) for segment in segments)


@dataclass(frozen=True)
class Manifest:
    """What a plugin declares about itself before any code runs."""

    name: str
    version: str = "0.0.0"
    description: str = ""
    entry: str = DEFAULT_ENTRY
    requires: str | None = None
    required: bool = False
    disabled: bool = False
    meta: Mapping[str, object] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, object], *, source: str = "") -> "Manifest":
        where = f" ({source})" if source else ""
        name = data.get("name")
        if not isinstance(name, str) or not name:
            raise ManifestError(f"{PLUGIN_MANIFEST}{where} needs a non-empty string `name`")
        if not is_plugin_name(name):
            raise ManifestError(
                f"{PLUGIN_MANIFEST}{where}: invalid plugin name {name!r}; use path "
                "segments of letters, digits, '.', '_' and '-' (a leading '@scope' is allowed)"
            )
        required = data.get("required", False)
        disabled = data.get("disabled", False)
        for key, value in (("required", required), ("disabled", disabled)):
            if not isinstance(value, bool):
                raise ManifestError(f"{PLUGIN_MANIFEST}{where}: `{key}` must be true or false")
        requires = data.get("requires")
        if requires is not None and not isinstance(requires, str):
            raise ManifestError(f"{PLUGIN_MANIFEST}{where}: `requires` must be a string")
        entry = data.get("entry", DEFAULT_ENTRY)
        if not isinstance(entry, str) or not entry:
            raise ManifestError(f"{PLUGIN_MANIFEST}{where}: `entry` must be a path")
        known = {
            "name",
            "version",
            "description",
            "entry",
            "requires",
            "required",
            "disabled",
        }
        meta = {key: value for key, value in data.items() if key not in known}
        return cls(
            name=name,
            version=str(data.get("version", "0.0.0")),
            description=str(data.get("description", "")),
            entry=entry,
            requires=requires,
            required=bool(required),
            disabled=bool(disabled),
            meta=meta,
        )

    def to_dict(self) -> dict[str, object]:
        out: dict[str, object] = {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "entry": self.entry,
        }
        if self.requires is not None:
            out["requires"] = self.requires
        if self.required:
            out["required"] = True
        if self.disabled:
            out["disabled"] = True
        out.update(self.meta)
        return out


def read_manifest(directory: Path) -> Manifest | None:
    """Read ``ctx.plugin.json`` from a plugin folder, or ``None`` when absent."""
    path = directory / PLUGIN_MANIFEST
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ManifestError(f"{path} is unreadable: {exc}") from exc
    if not isinstance(data, dict):
        raise ManifestError(f"{path}: the manifest must be a JSON object")
    manifest = Manifest.from_dict(data, source=str(path))
    if not manifest.description and "description" in data:
        manifest = Manifest(
            name=manifest.name,
            version=manifest.version,
            description=str(data.get("description") or ""),
            entry=manifest.entry,
            requires=manifest.requires,
            required=manifest.required,
            disabled=manifest.disabled,
            meta=manifest.meta,
        )
    return manifest


def write_manifest(directory: Path, manifest: Manifest) -> Path:
    path = directory / PLUGIN_MANIFEST
    path.write_text(json.dumps(manifest.to_dict(), indent=2) + "\n", encoding="utf-8")
    return path


__all__ = [
    "DEFAULT_ENTRY",
    "PLUGIN_MANIFEST",
    "SINGLE_FILE_SUFFIX",
    "Manifest",
    "ManifestError",
    "is_plugin_name",
    "read_manifest",
    "write_manifest",
]