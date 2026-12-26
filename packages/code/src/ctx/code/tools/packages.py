"""Explicit, human-gated external packages for ``run_python``.

Nothing here ever installs a package on its own. A run that asks for ``packages=[...]``
produces a :class:`PackagePlan` describing exactly what would be downloaded or changed
(spec, resolved version, source index) plus a clear statement of the sandbox's jail
boundaries. The host surfaces that plan and gets an allow/deny decision; only after an
explicit allow does :func:`install_packages` run a foreground ``pip install``, and only
then are the packages bound into the session as guarded module proxies.
"""

from __future__ import annotations

import asyncio
import contextvars
import importlib.metadata
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

DEFAULT_INDEX = "https://pypi.org/simple"
_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")
_VERSION = re.compile(
    r"^(?:(?:==|>=|<=|~=|!=|>|<)[A-Za-z0-9_.+*-]+)(?:,\s*(?:==|>=|<=|~=|!=|>|<)[A-Za-z0-9_.+*-]+)*$"
)

#: Set by the turn engine around an approved ``run_python`` call. ``None`` means no
#: decision was made, so the tool must fail closed rather than install anything.
package_approval: contextvars.ContextVar[bool | None] = contextvars.ContextVar(
    "run_python_package_approval", default=None
)

JAIL_NOTICE = (
    "Jail: approval lets these packages load inside the sandbox interpreter's tool-only gate; "
    "it does not grant ambient filesystem or network access. Package-level I/O "
    "(for example requests.get or open) is not blocked by an interpreter jail — "
    "approve only packages you trust."
)


class PackageError(Exception):
    """A bad spec, a denied request or a failed install."""


@dataclass(frozen=True)
class PackageSpec:
    raw: str
    name: str
    version: str = ""

    def __str__(self) -> str:
        return self.raw


@dataclass(frozen=True)
class PackagePlan:
    specs: list[PackageSpec]
    changes: list[str]
    index: str
    display: str


def parse_specs(values: list[str]) -> list[PackageSpec]:
    """Validate PEP 508-ish package specs; reject URLs, flags and shell metacharacters."""
    specs: list[PackageSpec] = []
    for value in values:
        raw = value.strip()
        if not raw or len(raw) > 200:
            raise PackageError(f"invalid package spec {value!r}")
        match = re.match(r"^([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)(?:\s*(.*))?$", raw)
        if match is None:
            raise PackageError(f"invalid package spec {value!r}")
        name, version = match.group(1), (match.group(2) or "").strip()
        if not _NAME.fullmatch(name) or (version and not _VERSION.fullmatch(version)):
            raise PackageError(f"invalid package spec {value!r}")
        specs.append(PackageSpec(raw=f"{name}{version}", name=name, version=version))
    return specs


def source_index() -> str:
    """The index pip would use, shown in the approval prompt."""
    return os.environ.get("PIP_INDEX_URL") or DEFAULT_INDEX


def _installed(spec: PackageSpec) -> str:
    try:
        version = importlib.metadata.version(spec.name)
    except importlib.metadata.PackageNotFoundError:
        return ""
    if not spec.version:
        return version
    try:
        from packaging.specifiers import SpecifierSet

        if version in SpecifierSet(spec.version.replace(" ", "")):
            return version
    except Exception:  # noqa: BLE001 - packaging is optional; dry-run resolves exactly
        return ""
    return ""


def plan_packages(values: list[str]) -> PackagePlan:
    """Resolve what would be downloaded/changed, without installing anything."""
    specs = parse_specs(values)
    index = source_index()
    changes: list[str] = []
    missing = [spec for spec in specs if not _installed(spec)]
    for spec in specs:
        if spec not in missing:
            changes.append(f"already installed: {spec.name} {_installed(spec)}")
    if missing:
        report = _dry_run([spec.raw for spec in missing], index)
        if report:
            changes = [*changes, *report]
        else:
            changes.extend(f"install {spec.raw} from {index}" for spec in missing)
    lines = ["run_python requests permission to install packages:", *[f"  - {c}" for c in changes]]
    lines.extend([f"Source index: {index}", JAIL_NOTICE])
    return PackagePlan(specs=specs, changes=changes, index=index, display="\n".join(lines))


def _dry_run(specs: list[str], index: str) -> list[str]:
    """Ask pip for a dry-run report: names, versions and source index, no changes."""
    with tempfile.TemporaryDirectory(prefix="ctx-pip-") as folder:
        report = Path(folder) / "report.json"
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "install",
                    "--dry-run",
                    "--quiet",
                    "--no-input",
                    "--disable-pip-version-check",
                    "--report",
                    str(report),
                    "--index-url",
                    index,
                    *specs,
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout).strip().splitlines()
                return [f"resolution failed: {detail[-1]}" if detail else "resolution failed"]
            data = json.loads(report.read_text() or "{}")
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            return [f"could not preview download: {exc}"]
    lines: list[str] = []
    for item in data.get("install", []):
        meta = item.get("metadata", {})
        name = meta.get("name", "?")
        version = meta.get("version", "")
        url = item.get("url", "")
        origin = ""
        if "://" in url:
            origin = url.split("://", 1)[0] + "://" + url.split("://", 1)[1].split("/", 1)[0]
        lines.append(f"download {name} {version}" + (f" from {origin}" if origin else ""))
    return lines


def install_packages(plan: PackagePlan) -> None:
    """Foreground pip install, called only after an explicit allow decision."""
    needed = [spec.raw for spec in plan.specs if not _installed(spec)]
    if not needed:
        return
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--quiet",
                "--no-input",
                "--disable-pip-version-check",
                "--index-url",
                plan.index,
                *needed,
            ],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PackageError(f"package install failed: {exc}") from None
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        raise PackageError(f"package install failed: {detail[-1] if detail else 'pip error'}")


def import_names(spec: PackageSpec) -> list[str]:
    """The top-level module names a distribution provides."""
    try:
        dist = importlib.metadata.distribution(spec.name)
        text = dist.read_text("top_level.txt") or ""
        names = [
            line.strip()
            for line in text.splitlines()
            if line.strip().isidentifier() and not line.strip().startswith("_")
        ]
        if names:
            return names
    except importlib.metadata.PackageNotFoundError:
        pass
    return [spec.name.replace("-", "_")]


async def bind_packages(sandbox: object, plan: PackagePlan) -> list[str]:
    """Bind approved packages into the sandbox as guarded module proxies."""
    add = getattr(sandbox, "add_package", None)
    if not callable(add):
        return []
    bound: list[str] = []
    for spec in plan.specs:
        for name in import_names(spec):
            try:
                await asyncio.to_thread(add, name)
            except (ImportError, AttributeError, ValueError):
                continue
            if name not in bound:
                bound.append(name)
    return bound
