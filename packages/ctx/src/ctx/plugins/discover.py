"""Finding plugins under the configured roots, the way a plugin tree is read.

A root is a folder people put plugins in. What discovery takes from it mirrors
the model the whole system is built on:

* a top-level folder is one plugin — a folder with a ``ctx.plugin.json`` or a
  ``plugin.py`` — or a repository listing its plugins in ``pyproject.toml``
  under ``[tool.ctx] plugins = [...]``;
* a top-level file ``<name>.plugin.py`` is a single-file plugin;
* the first root wins a name; two roots on the same ``stack`` shadow by
  specificity instead of fighting;
* anything that cannot be a plugin is reported as a problem, never raised, so
  one broken folder does not hide the rest of the tree.

Discovery never imports plugin code. :func:`load_plugin` is the separate step
that imports one, and it re-imports through a stable module name so a reload
replaces the old module rather than stacking a second copy.
"""

from __future__ import annotations

import contextlib
import fnmatch
import importlib.util
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

from ctx.plugins.errors import RowError
from ctx.plugins.manifest import (
    DEFAULT_ENTRY,
    SINGLE_FILE_SUFFIX,
    Manifest,
    ManifestError,
    is_plugin_name,
    read_manifest,
)
from ctx.plugins.plugin import Plugin, as_plugin

#: A CLI or harness supply. ``None`` leaves the root's own requiredness alone.
SelectFn = Callable[[list["DiscoveredPlugin"]], Mapping[str, "Selection"]]


@dataclass(frozen=True)
class Selection:
    """The app's answer for one discovered plugin."""

    kind: str = "load"
    required: bool | None = None
    reason: str = ""

    @property
    def load(self) -> bool:
        return self.kind != "exclude"


@dataclass(frozen=True)
class PluginRoot:
    """One folder discovery reads, and how it sits in the stack."""

    path: Path
    required: bool = False
    stack: str | None = None
    installed: bool = False


@dataclass(frozen=True)
class DiscoveredPlugin:
    """One plugin discovery found, before any of its code runs."""

    name: str
    path: Path
    entry: Path
    manifest: Manifest
    single_file: bool = False
    required: bool = False
    root: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": str(self.path),
            "entry": str(self.entry),
            "single_file": self.single_file,
            "required": self.required,
            "version": self.manifest.version,
            "description": self.manifest.description,
        }


@dataclass(frozen=True)
class Problem:
    """Something discovery refused to turn into a plugin."""

    path: Path
    text: str
    root: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"path": str(self.path), "text": self.text}


@dataclass
class Discovery:
    """Everything discovery found, including what it chose to leave out."""

    plugins: list[DiscoveredPlugin] = field(default_factory=list)
    shadowed: list[tuple[DiscoveredPlugin, Path]] = field(default_factory=list)
    excluded: list[tuple[DiscoveredPlugin, str]] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    choices: dict[str, Selection] = field(default_factory=dict)

    def by_name(self) -> dict[str, DiscoveredPlugin]:
        return {plugin.name: plugin for plugin in self.plugins}

    def selected(self) -> list[DiscoveredPlugin]:
        return list(self.plugins)

    def to_dict(self) -> dict[str, Any]:
        return {
            "plugins": [plugin.to_dict() for plugin in self.plugins],
            "shadowed": [
                {"plugin": plugin.to_dict(), "by": str(holder)} for plugin, holder in self.shadowed
            ],
            "excluded": [
                {"plugin": plugin.to_dict(), "reason": reason} for plugin, reason in self.excluded
            ],
            "problems": [problem.to_dict() for problem in self.problems],
        }


def _as_root(root: Path | str | PluginRoot) -> PluginRoot:
    return root if isinstance(root, PluginRoot) else PluginRoot(Path(root))


def _repo_plugin_listing(directory: Path) -> list[str] | None:
    """The plugin folders a repository lists in ``pyproject.toml``, if any."""
    pyproject = directory / "pyproject.toml"
    if not pyproject.exists():
        return None
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    table = data.get("tool", {}).get("ctx", {})
    if not isinstance(table, dict):
        return None
    listing = table.get("plugins")
    if not isinstance(listing, list) or not all(isinstance(item, str) for item in listing):
        return None
    return list(listing)


def _expand_listing(directory: Path, listing: Sequence[str]) -> tuple[list[Path], list[Problem]]:
    """Turn ``[tool.ctx] plugins`` entries into plugin folders."""
    folders: list[Path] = []
    problems: list[Problem] = []
    excluded: list[str] = [item[1:] for item in listing if item.startswith("!")]
    for item in listing:
        if item.startswith("!"):
            continue
        if any(ch in item for ch in "*?["):
            matches = sorted(directory.glob(item))
        else:
            matches = [directory / item]
        for match in matches:
            relative = match.relative_to(directory).as_posix()
            if any(fnmatch.fnmatch(relative, pattern) for pattern in excluded):
                continue
            if not match.is_dir():
                problems.append(Problem(match, "listed plugin folder does not exist"))
                continue
            folders.append(match)
    return folders, problems


def _entry_for(directory: Path, manifest: Manifest | None) -> Path | None:
    if manifest is not None:
        candidate = directory / manifest.entry
        return candidate if candidate.is_file() else None
    for candidate in (directory / DEFAULT_ENTRY, directory / "src" / DEFAULT_ENTRY):
        if candidate.is_file():
            return candidate
    return None


def _discover_folder(
    directory: Path, pname: str, root: Path
) -> tuple[DiscoveredPlugin | None, list[Problem]]:
    problems: list[Problem] = []
    try:
        manifest = read_manifest(directory)
    except ManifestError as exc:
        return None, [Problem(directory, str(exc), root)]
    entry = _entry_for(directory, manifest)
    if entry is None:
        expected = manifest.entry if manifest else f"{DEFAULT_ENTRY} (or src/{DEFAULT_ENTRY})"
        return None, [Problem(directory, f"no plugin entry: expected {expected}", root)]
    if not is_plugin_name(pname):
        return None, [Problem(directory, f"invalid plugin name {pname!r}", root)]
    if manifest is None:
        manifest = Manifest(name=pname)
    required = manifest.required
    return (
        DiscoveredPlugin(
            name=pname,
            path=directory,
            entry=entry,
            manifest=manifest,
            single_file=False,
            required=required,
            root=root,
        ),
        problems,
    )


def _discover_single_file(file: Path, root: Path) -> tuple[DiscoveredPlugin | None, list[Problem]]:
    pname = file.name[: -len(SINGLE_FILE_SUFFIX)]
    if not is_plugin_name(pname):
        return None, [Problem(file, f"invalid plugin name {pname!r}", root)]
    manifest = Manifest(name=pname, entry=file.name)
    return (
        DiscoveredPlugin(
            name=pname,
            path=root,
            entry=file,
            manifest=manifest,
            single_file=True,
            required=False,
            root=root,
        ),
        [],
    )


def _iter_root(root: PluginRoot) -> tuple[list[DiscoveredPlugin], list[Problem]]:
    """Every plugin and problem one root yields."""
    plugins: list[DiscoveredPlugin] = []
    problems: list[Problem] = []
    base = root.path
    if not base.exists():
        if root.required:
            problems.append(Problem(base, "required plugin root does not exist"))
        return plugins, problems
    if not base.is_dir():
        problems.append(Problem(base, "plugin root is not a folder"))
        return plugins, problems

    listing = _repo_plugin_listing(base)
    if listing is not None:
        folders, listing_problems = _expand_listing(base, listing)
        problems.extend(listing_problems)
        for folder in folders:
            relative = folder.relative_to(base).as_posix()
            found, found_problems = _discover_folder(folder, relative, base)
            problems.extend(found_problems)
            if found is not None:
                plugins.append(found)
        return plugins, problems

    for entry in sorted(base.iterdir()):
        if entry.name.startswith("."):
            continue
        if entry.is_dir():
            if _repo_plugin_listing(entry) is not None:
                # A top-level folder that is itself a repository of plugins.
                nested, nested_problems = _iter_root(PluginRoot(entry, stack=root.stack))
                problems.extend(nested_problems)
                for plugin in nested:
                    relative = (entry.name + "/" + plugin.name) if plugin.name else entry.name
                    plugins.append(
                        DiscoveredPlugin(
                            name=relative,
                            path=plugin.path,
                            entry=plugin.entry,
                            manifest=plugin.manifest,
                            single_file=plugin.single_file,
                            required=plugin.required,
                            root=base,
                        )
                    )
                continue
            found, found_problems = _discover_folder(entry, entry.name, base)
            problems.extend(found_problems)
            if found is not None:
                plugins.append(found)
            continue
        if entry.name.endswith(SINGLE_FILE_SUFFIX):
            found, found_problems = _discover_single_file(entry, base)
            problems.extend(found_problems)
            if found is not None:
                plugins.append(found)
    return plugins, problems


def discover_plugins(
    roots: Sequence[Path | str | PluginRoot], *, select: SelectFn | None = None
) -> Discovery:
    """Discover plugins across ``roots`` in order.

    A name found twice is shadowed when both roots share a stack (the earlier
    root is more specific); across different stacks or roots with no stack it
    is a problem. ``select`` receives the merged plugins and answers per name;
    an excluded plugin is not built or loaded but still owns its name.
    """
    found: list[DiscoveredPlugin] = []
    shadowed: list[tuple[DiscoveredPlugin, Path]] = []
    excluded: list[tuple[DiscoveredPlugin, str]] = []
    problems: list[Problem] = []
    owners: dict[str, tuple[DiscoveredPlugin, str | None, PluginRoot]] = {}

    for raw in roots:
        root = _as_root(raw)
        plugins, root_problems = _iter_root(root)
        problems.extend(root_problems)
        for plugin in plugins:
            holder = owners.get(plugin.name)
            if holder is None:
                owners[plugin.name] = (plugin, root.stack, root)
                found.append(plugin)
                continue
            _existing, existing_stack, _existing_root = holder
            if existing_stack is not None and existing_stack == root.stack:
                shadowed.append((plugin, _existing.path))
            else:
                problems.append(
                    Problem(
                        plugin.path,
                        f"duplicate plugin name {plugin.name!r} (also at {_existing.path})",
                        root.path,
                    )
                )

    choices: dict[str, Selection] = {}
    if select is not None:
        answers = select(list(found))
        for plugin in found:
            answer = answers.get(plugin.name)
            if answer is None:
                continue
            choices[plugin.name] = answer
            if not answer.load:
                excluded.append((plugin, answer.reason or "excluded"))
        chosen = [plugin for plugin in found if choices.get(plugin.name, Selection()).load]
    else:
        chosen = list(found)

    def _chosen_required(plugin: DiscoveredPlugin) -> bool:
        answer = choices.get(plugin.name)
        if answer is not None and answer.required is not None:
            return answer.required
        return plugin.required

    # An answer may upgrade requiredness; carry the answer into the record.
    chosen = [
        DiscoveredPlugin(
            name=plugin.name,
            path=plugin.path,
            entry=plugin.entry,
            manifest=plugin.manifest,
            single_file=plugin.single_file,
            required=_chosen_required(plugin),
            root=plugin.root,
        )
        for plugin in chosen
    ]
    return Discovery(
        plugins=chosen, shadowed=shadowed, excluded=excluded, problems=problems, choices=choices
    )


def _module_name(plugin_name: str) -> str:
    return "ctx_plugin_" + "".join(ch if ch.isalnum() else "_" for ch in plugin_name)


def import_entry(entry: Path, module_name: str) -> ModuleType:
    """Import a plugin's entry file under a stable module name.

    The plugin's folder is put on ``sys.path`` while the module executes so a
    plugin can import its own sibling modules. Re-importing the same name
    replaces the old module in ``sys.modules``, which is what a reload builds on.
    """
    directory = entry.parent
    package_init = directory / "__init__.py"
    spec = importlib.util.spec_from_file_location(
        module_name,
        entry,
        submodule_search_locations=[str(directory)] if package_init.is_file() else None,
    )
    if spec is None or spec.loader is None:
        raise RowError(f"cannot build an import spec for plugin entry {entry}")
    module = importlib.util.module_from_spec(spec)
    inserted = str(directory) not in sys.path
    if inserted:
        sys.path.insert(0, str(directory))
    try:
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
    finally:
        if inserted:
            with contextlib.suppress(ValueError):
                sys.path.remove(str(directory))
    return module


def _plugin_from_module(module: ModuleType, where: str) -> Plugin:
    target = getattr(module, "PLUGIN", None)
    if target is None:
        for value in vars(module).values():
            if isinstance(value, Plugin):
                target = value
                break
    if target is None:
        target = getattr(module, "apply", None)
    if target is None:
        raise RowError(f"plugin {where!r} exposes no PLUGIN export and no apply function")
    try:
        return as_plugin(target)
    except TypeError as exc:
        raise RowError(f"plugin {where!r} cannot be read as a plugin: {exc}") from exc


def load_plugin(plugin: DiscoveredPlugin) -> Plugin:
    """Import a discovered plugin and normalise it into a :class:`Plugin`."""
    module = import_entry(plugin.entry, _module_name(plugin.name))
    spec = _plugin_from_module(module, plugin.name)
    if plugin.required and not spec.required:
        spec = Plugin(
            name=spec.name,
            apply=spec.apply,
            inject=spec.inject,
            config=spec.config,
            meta=spec.meta,
            required=True,
        )
    return spec


def load_plugins(discovery: Discovery) -> list[tuple[DiscoveredPlugin, Plugin]]:
    """Load every chosen plugin, skipping the ones that fail to import."""
    loaded: list[tuple[DiscoveredPlugin, Plugin]] = []
    for plugin in discovery.plugins:
        try:
            loaded.append((plugin, load_plugin(plugin)))
        except Exception as exc:  # noqa: BLE001 - a broken plugin loses only itself
            discovery.problems.append(Problem(plugin.path, f"failed to load: {exc}", plugin.root))
    return loaded


def discover_plugin(folder: Path | str) -> Discovery:
    """Discover a single plugin folder, as a harness or ``plugin check`` does."""
    directory = Path(folder).expanduser().resolve()
    found, problems = _discover_folder(directory, directory.name, directory.parent)
    return Discovery(plugins=[found] if found is not None else [], problems=problems)


__all__ = [
    "DiscoveredPlugin",
    "Discovery",
    "PluginRoot",
    "Problem",
    "SelectFn",
    "Selection",
    "discover_plugin",
    "discover_plugins",
    "import_entry",
    "load_plugin",
    "load_plugins",
]
