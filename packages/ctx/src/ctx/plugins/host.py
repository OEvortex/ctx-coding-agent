"""The host: mount a row list into a live composition.

Activation is service-availability driven, exactly like the rows say it is. Row
order carries no load semantics — a row mounts as soon as every service it names
exists.

A plugin that fails is a failure of that plugin alone unless it is required or
the host was told to be strict: ``mount(isolate=True)`` records a broken plugin
and carries on, matching the "a broken patch loses only itself" rule the TUI
surface already follows. A row can be reloaded in place, which is what a file
watcher drives.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from ctx.plugins.context import Context
from ctx.plugins.errors import RequiredPluginError, ServiceMissingError
from ctx.plugins.events import EventHub
from ctx.plugins.loader import Row, resolve_plugin, validate_config
from ctx.plugins.plugin import Plugin, apply_plugin, as_plugin

log = logging.getLogger("ctx.plugins.host")


@dataclass(frozen=True)
class PluginFailure:
    """One row that could not mount, and why."""

    row_id: str
    name: str
    error: str
    required: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.row_id,
            "name": self.name,
            "error": self.error,
            "required": self.required,
        }


class PluginHost:
    """One mounted composition, with its own :class:`Context` and teardown."""

    def __init__(
        self,
        rows: Sequence[Row],
        *,
        hub: EventHub | None = None,
        base: Context | None = None,
        label: str = "",
        resolver: Callable[[str], Plugin] | None = None,
    ) -> None:
        self.rows = list(rows)
        self.hub = hub or EventHub()
        #: The root. It owns the composition-wide service table and any
        #: composition-wide effects; each row hangs off it as a scope, so a
        #: row's teardown unwinds only that row.
        self.base = base or Context(hub=self.hub, label=label or "root")
        #: ``name -> Plugin``. Defaults to the import resolver; a caller
        #: embedding plugin objects passes its own.
        self._resolver = resolver or resolve_plugin
        #: Plugins handed over as objects rather than import paths.
        self._inline: dict[str, Plugin] = {}
        self.mounted: list[tuple[Row, Plugin, Context, Any]] = []
        #: Rows that failed to mount. A required failure has already raised.
        self.failures: list[PluginFailure] = []
        self._last_config: dict[str, Any] = {}

    def add(self, plugin_obj: Any, *, row_id: str | None = None) -> Row:
        """Append a plugin object (not an import path) as a row.

        A row with the same id is taken over: the caller is substituting its own
        provider for that row, so it is re-enabled and pointed at the plugin
        object rather than at whatever import path it had.
        """
        spec = as_plugin(plugin_obj)
        self._inline[spec.name] = spec
        rid = row_id or spec.name
        for index, row in enumerate(self.rows):
            if row.id == rid:
                self.rows[index] = Row(id=rid, name=spec.name, config=row.config)
                return self.rows[index]
        row = Row(id=rid, name=spec.name)
        self.rows.append(row)
        return row

    def _resolve(self, name: str) -> Plugin:
        inline = self._inline.get(name)
        try:
            return inline if inline is not None else self._resolver(name)
        except Exception:
            raise

    # ---- mounting -------------------------------------------------------

    def mount(self, *, isolate: bool = False) -> Context:
        """Mount every enabled row. Returns the root context.

        ``isolate`` keeps a failing plugin to itself: the row is recorded in
        :attr:`failures` and the rest of the composition still mounts. A
        required plugin failing is always fatal.
        """
        pending = [row for row in self.rows if not row.is_disabled(self.base)]
        specs: dict[str, Plugin] = {}
        for row in list(pending):
            try:
                specs[row.id] = self._resolve(row.name)
            except Exception as exc:  # noqa: BLE001 - a broken plugin loses only itself
                pending.remove(row)
                if not isolate:
                    raise
                self._fail(row, exc)
        remaining = list(pending)
        while remaining:
            progressed = False
            for row in list(remaining):
                spec = specs[row.id]
                if any(key not in self.base for key in spec.inject):
                    continue
                try:
                    self._mount_one(row, spec)
                except Exception as exc:  # noqa: BLE001
                    if not isolate:
                        raise
                    self._fail(row, exc, spec=spec)
                remaining.remove(row)
                progressed = True
            if not progressed:

                def _needs(row: Row) -> str:
                    keys = [key for key in specs[row.id].inject if key not in self.base]
                    return f"{row.id} (needs {', '.join(keys)})"

                blockers = ", ".join(_needs(row) for row in remaining)
                message = "these rows can never mount: " + blockers
                if not isolate:
                    raise ServiceMissingError(message)
                for row in remaining:
                    self._fail(row, ServiceMissingError(message), spec=specs[row.id])
                break
        return self.base

    def _mount_one(self, row: Row, spec: Plugin) -> None:
        config = validate_config(spec, row)
        scope = Context(parent=self.base, label=row.id, service_owner=self.base)
        try:
            apply_plugin(spec, scope, config)
        except Exception:
            scope.dispose()
            raise
        self.mounted.append((row, spec, scope, config))
        self._last_config[row.id] = config

    def _fail(
        self,
        row: Row,
        exc: Exception,
        *,
        spec: Plugin | None = None,
    ) -> None:
        failure = PluginFailure(
            row_id=row.id,
            name=row.name,
            error=str(exc) or type(exc).__name__,
            required=bool(spec.required) if spec is not None else False,
        )
        self.failures.append(failure)
        log.warning("plugin row %r failed: %s", row.id, failure.error)
        if failure.required:
            raise RequiredPluginError(
                f"required plugin row {row.id!r} failed: {failure.error}"
            ) from exc

    # ---- reload ---------------------------------------------------------

    def reload(self, row_id: str, *, isolate: bool = True) -> bool:
        """Unmount one row and mount it again, re-resolving its plugin.

        Returns ``True`` when the row is mounted again. With ``isolate`` a
        failure is recorded and the old plugin is left unmounted rather than
        raising.
        """
        row = next((candidate for candidate in self.rows if candidate.id == row_id), None)
        if row is None:
            return False
        self.unmount(row_id)
        try:
            spec = self._resolve(row.name)
            self._mount_one(row, spec)
        except Exception as exc:  # noqa: BLE001
            if not isolate:
                raise
            self._fail(row, exc)
            return False
        return True

    def reload_all(self, *, isolate: bool = True) -> list[str]:
        """Reload every mounted row; returns the ids that came back."""
        reloaded: list[str] = []
        for row in list(self.rows):
            if row.is_disabled(self.base):
                continue
            if self.reload(row.id, isolate=isolate):
                reloaded.append(row.id)
        return reloaded

    # ---- teardown -------------------------------------------------------

    def dispose(self) -> None:
        """Unmount in reverse order, so providers outlive their consumers."""
        for _row, _spec, scope, _config in reversed(self.mounted):
            scope.dispose()
        self.mounted.clear()

    def unmount(self, row_id: str) -> bool:
        """Dispose one row. Returns ``False`` when it was not mounted."""
        for index, (row, _spec, scope, _config) in enumerate(self.mounted):
            if row.id == row_id:
                scope.dispose()
                self.mounted.pop(index)
                return True
        return False

    # ---- introspection --------------------------------------------------

    def row_ids(self) -> list[str]:
        return [row.id for row in self.rows]

    def mounted_ids(self) -> list[str]:
        return [row.id for row, _spec, _scope, _config in self.mounted]

    def status(self) -> list[dict[str, Any]]:
        """One record per row, for ``--dump-config`` and the plugin list."""
        mounted = {row.id: True for row, _s, _c, _cfg in self.mounted}
        disabled = {row.id for row in self.rows if row.is_disabled(self.base)}
        failed = {failure.row_id: failure for failure in self.failures}
        return [
            {
                "id": row.id,
                "name": row.name,
                "disabled": row.id in disabled,
                "mounted": mounted.get(row.id, False),
                "config": dict(row.config),
                "failed": failed[row.id].to_dict() if row.id in failed else None,
            }
            for row in self.rows
        ]


def compose(
    rows: Iterable[Row],
    *,
    hub: EventHub | None = None,
    base: Context | None = None,
    label: str = "",
    isolate: bool = False,
) -> PluginHost:
    """Convenience: build a host and mount it in one step."""
    host = PluginHost(list(rows), hub=hub, base=base, label=label)
    host.mount(isolate=isolate)
    return host


__all__ = ["PluginFailure", "PluginHost", "compose"]
