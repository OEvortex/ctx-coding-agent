"""The plugin kernel: one composition is a list of addressable plugin rows.

A plugin names the services it needs instead of importing the things that
provide them, so anything in this package can be replaced from a row. The
minimal shape::

    from ctx.plugins import plugin, PluginHost

    @plugin(name="my-tool", inject=("tools",))
    def apply(ctx, config):
        ctx.tools.register(MyTool())

Composition, mounting, and layering::

    from ctx.plugins import load_profile, PluginHost

    rows = load_profile("headless", patches=["/tmp/extra.yml"])
    host = PluginHost(rows)
    host.mount()
    ctx = host.base
    ...
    host.dispose()
"""

from __future__ import annotations

from ctx.plugins.bootstrap import active_context, active_host, boot, reset, shutdown
from ctx.plugins.builtins.tools._register import mount_tool
from ctx.plugins.check import CheckFinding, check_plugin, has_errors
from ctx.plugins.context import STANDARD_KEYS, Context
from ctx.plugins.discover import (
    DiscoveredPlugin,
    Discovery,
    PluginRoot,
    Problem,
    Selection,
    discover_plugin,
    discover_plugins,
    load_plugin,
)
from ctx.plugins.errors import (
    ConfigError,
    CycleError,
    DuplicateRowError,
    EventModeError,
    PatchError,
    PluginError,
    RequiredPluginError,
    RowError,
    ServiceMissingError,
)
from ctx.plugins.events import DispatchMode, EventHub
from ctx.plugins.host import PluginFailure, PluginHost, compose
from ctx.plugins.loader import (
    Row,
    apply_patch,
    load_yaml,
    load_yaml_file,
    resolve_plugin,
    rows_from_layer,
    validate_config,
)
from ctx.plugins.manager import PluginManager, default_roots
from ctx.plugins.manifest import Manifest, ManifestError, is_plugin_name
from ctx.plugins.plugin import Plugin, Service, apply_plugin, as_plugin, plugin
from ctx.plugins.profile import (
    DEFAULT_PROFILE,
    dump_config,
    load_profile,
    profile_dir,
    profiles_dir,
)
from ctx.plugins.scaffold import new_plugin
from ctx.plugins.sources import InstallResult, SourceSpec, install_source, parse_source
from ctx.plugins.store import PluginRecord, PluginStore
from ctx.plugins.testkit import PluginTest, test_plugin
from ctx.plugins.watcher import PluginWatcher, WatchTarget

__all__ = [
    "DEFAULT_PROFILE",
    "STANDARD_KEYS",
    "CheckFinding",
    "ConfigError",
    "Context",
    "CycleError",
    "DiscoveredPlugin",
    "Discovery",
    "DispatchMode",
    "DuplicateRowError",
    "EventHub",
    "EventModeError",
    "InstallResult",
    "Manifest",
    "ManifestError",
    "PatchError",
    "Plugin",
    "PluginError",
    "PluginFailure",
    "PluginHost",
    "PluginManager",
    "PluginRecord",
    "PluginRoot",
    "PluginStore",
    "PluginTest",
    "PluginWatcher",
    "Problem",
    "RequiredPluginError",
    "Row",
    "RowError",
    "Selection",
    "Service",
    "ServiceMissingError",
    "SourceSpec",
    "WatchTarget",
    "active_context",
    "active_host",
    "apply_patch",
    "apply_plugin",
    "as_plugin",
    "boot",
    "check_plugin",
    "compose",
    "default_roots",
    "discover_plugin",
    "discover_plugins",
    "dump_config",
    "has_errors",
    "install_source",
    "is_plugin_name",
    "load_plugin",
    "load_profile",
    "load_yaml",
    "load_yaml_file",
    "mount_tool",
    "new_plugin",
    "parse_source",
    "plugin",
    "profile_dir",
    "profiles_dir",
    "reset",
    "resolve_plugin",
    "rows_from_layer",
    "shutdown",
    "test_plugin",
    "validate_config",
]
