from __future__ import annotations

from pathlib import Path

import pytest
from ctx.plugins.discover import discover_plugin, load_plugin
from ctx.plugins.errors import RequiredPluginError
from ctx.plugins.host import PluginHost
from ctx.plugins.loader import Row
from ctx.plugins.manifest import Manifest, write_manifest
from ctx.plugins.plugin import Plugin
from ctx.plugins.watcher import PluginWatcher, WatchTarget


def write_plugin(folder: Path, name: str, *, value: str = "one", required: bool = False) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    write_manifest(folder, Manifest(name=name, required=required))
    (folder / "plugin.py").write_text(
        "from ctx.plugins import plugin\n\n"
        f'@plugin(name="{name}")\n'
        "def apply(ctx, config):\n"
        f'    ctx.provide("probe", "{value}")\n\n'
        "PLUGIN = apply\n",
        encoding="utf-8",
    )
    return folder


def load_from(folder: Path) -> tuple[str, Plugin]:
    discovery = discover_plugin(folder)
    discovered = discovery.plugins[0]
    return discovered.name, load_plugin(discovered)


def test_isolate_keeps_a_broken_plugin_from_taking_the_rest(tmp_path: Path) -> None:
    good = write_plugin(tmp_path / "good", "good")
    broken = write_plugin(tmp_path / "broken", "broken")
    (broken / "plugin.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    good_name, good_spec = load_from(good)

    def resolver(name: str):
        if name == "broken":
            return load_from(broken)[1]
        return good_spec

    rows = [Row(id=good_name, name=good_name), Row(id="broken", name="broken")]
    host = PluginHost(rows, resolver=resolver)
    host.mount(isolate=True)
    try:
        assert host.base["probe"] == "one"
        assert [failure.row_id for failure in host.failures] == ["broken"]
    finally:
        host.dispose()


def test_required_plugin_failure_raises() -> None:
    from ctx.plugins import Plugin

    def boom(ctx, config):
        raise RuntimeError("boom")

    spec = Plugin(name="required", apply=boom, required=True)
    host = PluginHost([Row(id="required", name="required")], resolver=lambda _name: spec)
    with pytest.raises(RequiredPluginError):
        host.mount(isolate=True)


def test_reload_re_imports_the_plugin(tmp_path: Path) -> None:
    folder = write_plugin(tmp_path / "live", "live", value="one")
    name, _spec = load_from(folder)
    host = PluginHost([Row(id=name, name=name)], resolver=lambda _name: load_from(folder)[1])
    host.mount(isolate=True)
    try:
        assert host.base["probe"] == "one"
        write_plugin(folder, "live", value="two-longer")
        assert host.reload(name)
        assert host.base["probe"] == "two-longer"
    finally:
        host.dispose()


def test_watcher_poll_reloads_changed_plugin(tmp_path: Path) -> None:
    folder = write_plugin(tmp_path / "watched", "watched", value="one")
    name, _spec = load_from(folder)
    host = PluginHost([Row(id=name, name=name)], resolver=lambda _name: load_from(folder)[1])
    host.mount(isolate=True)
    watcher = PluginWatcher(host, [WatchTarget(row_id=name, path=folder)])
    try:
        assert watcher.poll_once() == []
        write_plugin(folder, "watched", value="two-longer")
        assert watcher.poll_once() == [name]
        assert host.base["probe"] == "two-longer"
    finally:
        watcher.stop()
        host.dispose()
