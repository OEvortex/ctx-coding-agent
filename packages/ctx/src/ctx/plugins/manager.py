"""The high-level plugin manager: roots, discovery, on/off, and installation.

This is the piece a CLI or a boot sequence talks to. It puts the pieces
together — discovery over the configured roots, the per-profile store that
remembers what is on and where it came from, and installation — so a caller
never has to know where a plugin sits.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ctx.plugins.discover import (
    DiscoveredPlugin,
    Discovery,
    PluginRoot,
    SelectFn,
    discover_plugins,
    load_plugin,
)
from ctx.plugins.loader import Row
from ctx.plugins.plugin import Plugin
from ctx.plugins.profile import DEFAULT_PROFILE
from ctx.plugins.sources import InstallResult, install_source, remove_source
from ctx.plugins.store import PluginStore, plugins_dir, profile_plugins_dir

log = logging.getLogger("ctx.plugins.manager")


def default_roots(
    profile: str = DEFAULT_PROFILE, cwd: Path | str | None = None
) -> list[PluginRoot]:
    """The roots discovery reads, most specific first.

    A project's ``.ctx/plugins`` wins over the profile's own plugins, which
    wins over the shared plugin root. They share one stack so a more specific
    root shadows rather than collides.
    """
    roots: list[PluginRoot] = []
    if cwd is not None:
        roots.append(PluginRoot(Path(cwd) / ".ctx" / "plugins", stack="ctx"))
    roots.append(PluginRoot(profile_plugins_dir(profile), stack="ctx"))
    roots.append(PluginRoot(plugins_dir(), stack="ctx"))
    return roots


class PluginManager:
    """Everything plugin installation and discovery need, for one profile."""

    def __init__(
        self,
        profile: str = DEFAULT_PROFILE,
        *,
        cwd: Path | str | None = None,
        roots: Sequence[PluginRoot] | None = None,
        store: PluginStore | None = None,
    ) -> None:
        self.profile = profile
        self.cwd = Path(cwd) if cwd is not None else None
        self._roots = list(roots) if roots is not None else default_roots(profile, cwd)
        self._store = store or PluginStore(profile)

    # ---- state -----------------------------------------------------------

    @property
    def roots(self) -> list[PluginRoot]:
        return list(self._roots)

    @property
    def store(self) -> PluginStore:
        return self._store

    @property
    def install_root(self) -> Path:
        return profile_plugins_dir(self.profile)

    # ---- discovery -------------------------------------------------------

    def discovery(self, *, select: SelectFn | None = None) -> Discovery:
        """Discover the roots and drop the plugins the store itself turned off."""
        discovery = discover_plugins(self._roots, select=select)
        enabled: list[DiscoveredPlugin] = []
        for plugin in discovery.plugins:
            if not self._store.enabled(plugin.name) or plugin.manifest.disabled:
                discovery.excluded.append((plugin, "turned off"))
                continue
            enabled.append(plugin)
        discovery.plugins = enabled
        return discovery

    def enabled(self) -> list[DiscoveredPlugin]:
        return self.discovery().plugins

    def rows(self, *, isolate: bool = True) -> list[tuple[Row, Plugin]]:
        """Discover, load, and turn enabled plugins into host rows."""
        rows: list[tuple[Row, Plugin]] = []
        for plugin in self.discovery().plugins:
            try:
                spec = load_plugin(plugin)
            except Exception as exc:  # noqa: BLE001 - discovery reports it; keep the rest
                log.warning("skipped plugin %s: %s", plugin.name, exc)
                continue
            rows.append((Row(id=plugin.name, name=spec.name), spec))
        return rows

    # ---- install / remove ------------------------------------------------

    def install(self, source: str) -> InstallResult:
        return install_source(
            source, root=self.install_root, profile=self.profile, base=self.cwd, store=self._store
        )

    def remove(self, source: str) -> InstallResult:
        return remove_source(
            source, root=self.install_root, base=self.cwd, profile=self.profile, store=self._store
        )

    # ---- on / off --------------------------------------------------------

    def enable(self, *names: str) -> list[str]:
        changed: list[str] = []
        for name in names:
            self._store.set_enabled(name, True)
            changed.append(name)
        return changed

    def disable(self, *names: str) -> list[str]:
        changed: list[str] = []
        for name in names:
            self._store.set_enabled(name, False)
            changed.append(name)
        return changed

    # ---- introspection ---------------------------------------------------

    def listing(self) -> list[dict[str, Any]]:
        """One record per discovered plugin plus the store's records."""
        discovery = self.discovery()
        found = {plugin.name: plugin for plugin in discovery.plugins}
        excluded = {plugin.name: reason for plugin, reason in discovery.excluded}
        records = self._store.records()
        out: list[dict[str, Any]] = []
        for name in sorted(set(found) | set(records)):
            plugin = found.get(name)
            record = records.get(name)
            entry: dict[str, Any] = {
                "name": name,
                "enabled": self._store.enabled(name),
                "source": record.source if record else "",
                "version": (
                    plugin.manifest.version if plugin else (record.version if record else "")
                ),
                "description": plugin.manifest.description if plugin else "",
                "path": str(plugin.path) if plugin else (record.path if record else ""),
                "found": plugin is not None,
            }
            if name in excluded:
                entry["enabled"] = False
                entry["reason"] = excluded[name]
            out.append(entry)
        return out


__all__ = ["PluginManager", "default_roots"]
