"""Plugin sources and installing them into a plugin root.

A source is written the way a person writes it, and parsed at the trust
boundary into a request that carries no secret:

* ``dir:<path>``, a ``/``/``~``/``./`` path, or an existing folder — a plugin
  (or a repository of plugins) on this computer, linked into the root;
* ``git:<host>/<path>[@<ref>]`` or a git URL — a plugin repository, shallow
  cloned into the root at that ref;
* ``pypi:<name>[@<version>]`` (or ``pip:``) — an installed distribution that
  exports ``ctx.plugins`` entry points.

Installing never runs plugin code. It only places the files where discovery
looks, inspects what it found, and records the source against each plugin it
brought in.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ctx.plugins.discover import Discovery, discover_plugins
from ctx.plugins.install import install as install_distribution
from ctx.plugins.store import PluginRecord, PluginStore

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_SCP = re.compile(r"^[A-Za-z0-9._-]+@[A-Za-z0-9._-]+:")
_URL = re.compile(r"^(https?|ssh|git)://", re.IGNORECASE)


@dataclass(frozen=True)
class SourceSpec:
    """A parsed plugin source: what to fetch and what to call it."""

    kind: str  # "dir" | "git" | "pypi"
    value: str
    ref: str = ""
    name: str = ""

    @property
    def request(self) -> str:
        if self.kind == "dir":
            return f"dir:{self.value}"
        if self.kind == "git":
            return f"git:{self.value}{'@' + self.ref if self.ref else ''}"
        return f"pypi:{self.value}{'@' + self.ref if self.ref else ''}"


@dataclass(frozen=True)
class Refused:
    why: str


@dataclass(frozen=True)
class InstallResult:
    ok: bool
    names: tuple[str, ...] = ()
    message: str = ""


def _refuse(why: str) -> Refused:
    return Refused(why)


def _split_ref(value: str) -> tuple[str, str]:
    """Split a trailing ``@<ref>`` without mistaking an scp address for one."""
    if "@" not in value:
        return value, ""
    if _SCP.match(value):
        return value, ""
    head, _, tail = value.rpartition("@")
    if not head or "/" in tail:
        return value, ""
    return head, tail


def parse_source(text: str, base: Path | str | None = None) -> SourceSpec | Refused:
    """Parse ``text`` into a :class:`SourceSpec`, or explain the refusal."""
    source = text.strip()
    if not source:
        return _refuse("the source is empty")
    if source.startswith("-"):
        return _refuse(f"{source!r} reads as an option, not a source")

    if source.startswith("dir:"):
        raw = source[len("dir:") :]
        if not raw:
            return _refuse("dir: needs a path")
        return _dir_spec(raw, base)
    if source.startswith("pip:"):
        return _pypi_spec(source[len("pip:") :])
    if source.startswith("pypi:"):
        return _pypi_spec(source[len("pypi:") :])
    if source.startswith("git:"):
        raw = source[len("git:") :]
        if not raw:
            return _refuse("git: needs a repository")
        return _git_spec(raw)
    if _URL.match(source) or _SCP.match(source):
        return _git_spec(source)

    looks_like_path = (
        source.startswith(("/", "~", "./", "../"))
        or source.startswith(".")
        or (len(source) > 2 and source[1] == ":")
    )
    if looks_like_path:
        return _dir_spec(source, base)
    if "/" in source or source.endswith(".git"):
        return _git_spec(source)
    return _pypi_spec(source)


def _dir_spec(raw: str, base: Path | str | None) -> SourceSpec | Refused:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        if base is None:
            return _refuse(f"relative folder {raw!r} needs a base directory")
        path = (Path(base) / path).resolve()
    if not path.exists():
        return _refuse(f"{path} does not exist")
    if not path.is_dir():
        return _refuse(f"{path} is not a folder")
    return SourceSpec(kind="dir", value=str(path), name=path.name)


def _git_spec(raw: str) -> SourceSpec:
    address, ref = _split_ref(raw)
    name = address.rstrip("/").removesuffix(".git").rsplit("/", 1)[-1]
    if ":" in name and "/" not in name:
        name = name.rsplit(":", 1)[-1]
    return SourceSpec(kind="git", value=address, ref=ref, name=name)


def _pypi_spec(raw: str) -> SourceSpec | Refused:
    value, ref = _split_ref(raw.strip())
    if not value or not _NAME.match(value):
        return _refuse(f"{raw!r} is not a package name")
    return SourceSpec(kind="pypi", value=value, ref=ref, name=value)


def install_source(
    source: str,
    *,
    root: Path,
    profile: str | None = None,
    base: Path | str | None = None,
    store: PluginStore | None = None,
) -> InstallResult:
    """Install a plugin source into ``root`` and record what it brought in."""
    parsed = parse_source(source, base=base)
    if isinstance(parsed, Refused):
        return InstallResult(False, message=parsed.why)

    root.mkdir(parents=True, exist_ok=True)
    if parsed.kind == "dir":
        return _install_dir(parsed, root=root, profile=profile, store=store)
    if parsed.kind == "git":
        return _install_git(parsed, root=root, profile=profile, store=store)
    return _install_pypi(parsed, profile=profile, store=store)


def _record_names(
    parsed: SourceSpec,
    root: Path,
    *,
    installed_path: Path | None,
    profile: str | None,
    store: PluginStore | None,
) -> Discovery:
    discovery = discover_plugins([root])
    state = store or (PluginStore(profile) if profile is not None else None)
    if state is not None and installed_path is not None:
        for plugin in discovery.plugins:
            try:
                plugin.path.resolve().relative_to(installed_path.resolve())
            except ValueError:
                continue
            state.put(
                PluginRecord(
                    name=plugin.name,
                    source=parsed.request,
                    version=plugin.manifest.version,
                    path=str(plugin.path),
                    enabled=True,
                )
            )
    return discovery


def _install_dir(
    parsed: SourceSpec,
    *,
    root: Path,
    profile: str | None,
    store: PluginStore | None,
) -> InstallResult:
    source = Path(parsed.value)
    target = root / source.name
    if target.exists() or target.is_symlink():
        return InstallResult(False, message=f"{target} already exists")
    try:
        target.symlink_to(source, target_is_directory=True)
    except OSError:
        shutil.copytree(source, target)
    discovery = _record_names(
        parsed, root, installed_path=target, profile=profile, store=store
    )
    names = tuple(
        plugin.name for plugin in discovery.plugins if _under(plugin.path, target)
    )
    if not names:
        return InstallResult(False, message=f"{source} holds no plugin discovery found")
    return InstallResult(True, names=names, message=f"installed {', '.join(names)}")


def _install_git(
    parsed: SourceSpec,
    *,
    root: Path,
    profile: str | None,
    store: PluginStore | None,
) -> InstallResult:
    if parsed.value.startswith("-"):
        return InstallResult(False, message=f"refusing option-like git address {parsed.value!r}")
    target = root / (parsed.name or "plugin")
    if target.exists():
        return InstallResult(False, message=f"{target} already exists")
    command = ["git", "clone", "--depth", "1"]
    if parsed.ref:
        if parsed.ref.startswith("-"):
            return InstallResult(False, message=f"refusing option-like ref {parsed.ref!r}")
        command += ["--branch", parsed.ref]
    command += [parsed.value, str(target)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, errors="replace")
    except OSError as exc:
        return InstallResult(False, message=str(exc))
    if result.returncode != 0:
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        return InstallResult(False, message=(result.stderr or result.stdout).strip())
    discovery = _record_names(
        parsed, root, installed_path=target, profile=profile, store=store
    )
    names = tuple(plugin.name for plugin in discovery.plugins if _under(plugin.path, target))
    if not names:
        return InstallResult(False, message=f"{parsed.value} holds no plugin discovery found")
    return InstallResult(True, names=names, message=f"installed {', '.join(names)}")


def _install_pypi(
    parsed: SourceSpec,
    *,
    profile: str | None,
    store: PluginStore | None,
) -> InstallResult:
    spec = parsed.value + (f"=={parsed.ref}" if parsed.ref else "")
    ok, message = install_distribution(spec, profile=profile or "default")
    if not ok:
        return InstallResult(False, message=message)
    state = store or (PluginStore(profile) if profile is not None else None)
    if state is not None:
        state.put(
            PluginRecord(
                name=parsed.value,
                source=parsed.request,
                version=parsed.ref,
                path="",
                enabled=True,
            )
        )
    return InstallResult(True, names=(parsed.value,), message=message)


def _under(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def remove_source(
    source: str,
    *,
    root: Path,
    base: Path | str | None = None,
    profile: str | None = None,
    store: PluginStore | None = None,
) -> InstallResult:
    """Remove a previously installed directory or git source from ``root``."""
    parsed = parse_source(source, base=base)
    if isinstance(parsed, Refused):
        return InstallResult(False, message=parsed.why)
    target = root / (parsed.name or Path(parsed.value).name)
    if not target.exists() and not target.is_symlink():
        return InstallResult(False, message=f"{target} is not installed")
    if target.is_symlink() or target.is_file():
        target.unlink()
    else:
        shutil.rmtree(target)
    if parsed.kind == "pypi":
        return InstallResult(False, message="pypi plugins are removed with pip, not a root")
    state = store or (PluginStore(profile) if profile is not None else None)
    if state is not None:
        for name in [n for n, r in state.records().items() if r.source == parsed.request]:
            state.remove(name)
    return InstallResult(True, message=f"removed {target.name}")


__all__ = [
    "InstallResult",
    "Refused",
    "SourceSpec",
    "install_source",
    "parse_source",
    "remove_source",
]