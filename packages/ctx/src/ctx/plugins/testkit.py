"""Loading a plugin on its own, the way a plugin's own test suite wants to.

A harness mounts the plugin into a fresh composition with the services it names
pre-provided, and hands back the context and the captured failures. It is the
same path discovery and the host take, so a plugin tested here is a plugin the
app can load.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from ctx.plugins.builtins.commands import CommandService
from ctx.plugins.context import Context
from ctx.plugins.discover import Discovery, Problem, discover_plugin, load_plugin
from ctx.plugins.host import PluginFailure, PluginHost
from ctx.plugins.loader import Row
from ctx.plugins.plugin import Plugin
from ctx.plugins.services import ToolService

#: Registry services a plugin may inject that the harness can supply by itself.
_DEFAULT_SERVICES: dict[str, Any] = {"tools": ToolService, "commands": CommandService}


@dataclass
class PluginTest:
    """One plugin mounted alone, with its failures captured."""

    plugin: Plugin | None
    host: PluginHost
    discovery: Discovery
    _closed: bool = field(default=False)

    @property
    def ctx(self) -> Context:
        return self.host.base

    @property
    def failures(self) -> list[PluginFailure]:
        return list(self.host.failures)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.host.dispose()


def test_plugin(
    folder: Path | str,
    *,
    services: Mapping[str, Any] | None = None,
    config: Mapping[str, Any] | None = None,
    isolate: bool = True,
) -> PluginTest:
    """Discover, load, and mount the plugin in ``folder`` on its own."""
    discovery = discover_plugin(folder)
    host = PluginHost([], label=f"test:{Path(folder).name}")
    for key, value in (services or {}).items():
        host.base.provide(key, value)
    plugin: Plugin | None = None
    if discovery.plugins:
        discovered = discovery.plugins[0]
        try:
            plugin = load_plugin(discovered)
        except Exception as exc:  # noqa: BLE001
            discovery.problems.append(Problem(discovered.path, f"failed to load: {exc}"))
        if plugin is not None:
            for key in plugin.inject:
                if key not in host.base and key in _DEFAULT_SERVICES:
                    host.base.provide(key, _DEFAULT_SERVICES[key]())
            host._inline[plugin.name] = plugin
            host.rows.append(Row(id=discovered.name, name=plugin.name, config=dict(config or {})))
            host.mount(isolate=isolate)
    return PluginTest(plugin=plugin, host=host, discovery=discovery)


#: Pytest collects any imported name starting with ``test_``; this is a harness
#: helper, not a test case.
cast(Any, test_plugin).__test__ = False


__all__ = ["PluginTest", "test_plugin"]
