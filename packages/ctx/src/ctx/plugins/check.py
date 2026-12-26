"""Checking a plugin folder the way loading it would, without a running app.

One line per finding, the shape ``ctx plugin check`` prints. Errors are things
that would stop the plugin loading; warnings are things that load but look
wrong (a manifest name that does not match the folder, a missing description).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ctx.core.version import VERSION
from ctx.plugins.discover import _module_name, _plugin_from_module, import_entry
from ctx.plugins.install import _satisfies
from ctx.plugins.manifest import ManifestError, read_manifest


@dataclass(frozen=True)
class CheckFinding:
    level: str  # "error" | "warning"
    path: Path
    text: str

    def to_dict(self) -> dict[str, str]:
        return {"level": self.level, "path": str(self.path), "text": self.text}


def check_plugin(folder: Path | str) -> list[CheckFinding]:
    """Run every check on a plugin folder; never raises."""
    directory = Path(folder).expanduser().resolve()
    findings: list[CheckFinding] = []
    if not directory.is_dir():
        return [CheckFinding("error", directory, "not a folder")]

    try:
        manifest = read_manifest(directory)
    except ManifestError as exc:
        findings.append(CheckFinding("error", directory / "ctx.plugin.json", str(exc)))
        manifest = None

    if manifest is None:
        entry = directory / "plugin.py"
        if not entry.is_file():
            findings.append(
                CheckFinding("error", directory, "no ctx.plugin.json and no plugin.py")
            )
            return findings
        findings.append(
            CheckFinding(
                "warning", directory, "no ctx.plugin.json; discovery uses the folder name"
            )
        )
        name = directory.name
        entry_path = entry
        version = "0.0.0"
        requires = None
    else:
        name = manifest.name
        entry_path = directory / manifest.entry
        version = manifest.version
        requires = manifest.requires
        if manifest.name != directory.name:
            findings.append(
                CheckFinding(
                    "warning",
                    directory / "ctx.plugin.json",
                    f"manifest name {manifest.name!r} differs from the folder "
                    f"name {directory.name!r}",
                )
            )
        if not manifest.description:
            findings.append(
                CheckFinding("warning", directory / "ctx.plugin.json", "no description")
            )

    if requires is not None and not _satisfies(VERSION, requires):
        findings.append(
            CheckFinding(
                "error",
                directory / "ctx.plugin.json",
                f"requires ctx {requires}, running {VERSION}",
            )
        )

    if not entry_path.is_file():
        findings.append(CheckFinding("error", entry_path, "entry module does not exist"))
        return findings

    try:
        module = import_entry(entry_path, _module_name(name))
        spec = _plugin_from_module(module, name)
        if not spec.name:
            findings.append(CheckFinding("warning", entry_path, "plugin has no name"))
    except Exception as exc:  # noqa: BLE001 - reporting is the point
        findings.append(CheckFinding("error", entry_path, f"failed to load: {exc}"))
        return findings

    findings.append(CheckFinding("info", directory, f"ok: {name} {version}"))
    return findings


def check_json(findings: list[CheckFinding]) -> str:
    return json.dumps([finding.to_dict() for finding in findings], indent=2)


def has_errors(findings: list[CheckFinding]) -> bool:
    return any(finding.level == "error" for finding in findings)


__all__ = ["CheckFinding", "check_json", "check_plugin", "has_errors"]
