"""Booting a composition, and the one the process is currently running.

``boot`` mounts a profile and keeps the host reachable for the lifetime of the
run. Everything downstream reads seams from it rather than importing
implementations, which is what makes the row list authoritative: the row list is
what decided which ``ctx.tools`` you have.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from pathlib import Path

from ctx.plugins.context import Context
from ctx.plugins.host import PluginHost
from ctx.plugins.profile import DEFAULT_PROFILE, load_profile

log = logging.getLogger("ctx.plugins.bootstrap")

_ACTIVE: PluginHost | None = None


def boot(
    profile: str | None = None,
    patches: Sequence[str | Path] | None = None,
    *,
    cwd: str | None = None,
    discover: bool = True,
) -> PluginHost:
    """Mount a profile and make its host the active one.

    ``patches`` are applied after the profile's own layer, in order. ``discover``
    also mounts the plugins found under the profile's plugin roots, the way Pi
    loads its plugin folders. A broken discovered plugin is recorded on the host
    rather than taking the boot down.
    """
    global _ACTIVE
    name = profile or os.environ.get("CTX_PROFILE") or DEFAULT_PROFILE
    rows = load_profile(name, patches)
    host = PluginHost(rows, label=name)
    if discover:
        from ctx.plugins.discover import load_plugin
        from ctx.plugins.manager import PluginManager

        manager = PluginManager(name, cwd=cwd)
        for discovered in manager.enabled():
            try:
                spec = load_plugin(discovered)
            except Exception as exc:  # noqa: BLE001 - one broken plugin loses only itself
                log.warning("skipped plugin %s: %s", discovered.name, exc)
                continue
            if discovered.name in {row.id for row in host.rows}:
                continue
            host.add(spec, row_id=discovered.name)
    host.mount(isolate=discover)
    _ACTIVE = host
    _install_provider_bridge(host)
    return host


def _install_provider_bridge(host: PluginHost) -> None:
    """Expose the provider hook points to the composition's event hub.

    Lazy imports: the plugin kernel must not depend on ``ctx.ai`` at module
    load, and the bridge is idempotent (the first composition wins).
    """
    from ctx.ai.provider_hooks import install_provider_bridge
    from ctx.plugins.bus import ExtensionBus

    install_provider_bridge(ExtensionBus(host.hub))


def active_host() -> PluginHost | None:
    return _ACTIVE


def active_context() -> Context | None:
    return _ACTIVE.base if _ACTIVE is not None else None


def reset() -> None:
    """Dispose the active composition. Used by tests and by a reload."""
    global _ACTIVE
    if _ACTIVE is not None:
        _ACTIVE.dispose()
    _ACTIVE = None


def shutdown() -> None:
    reset()


__all__ = ["DEFAULT_PROFILE", "active_context", "active_host", "boot", "reset", "shutdown"]
