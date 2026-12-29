from __future__ import annotations

from pathlib import Path

from ctx.plugins.discover import discover_plugins
from ctx.plugins.manager import PluginManager
from ctx.plugins.manifest import Manifest, write_manifest
from ctx.plugins.sources import Refused, install_source, parse_source, remove_source
from ctx.plugins.store import PluginStore


def make_plugin(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    write_manifest(folder, Manifest(name=name, description="a test plugin"))
    (folder / "plugin.py").write_text(
        "from ctx.plugins import plugin\n\n"
        f'@plugin(name="{name}")\n'
        "def apply(ctx, config):\n"
        '    ctx.provide("probe", "ok")\n\n'
        "PLUGIN = apply\n",
        encoding="utf-8",
    )
    return folder


def test_parse_dir_source_round_trips(tmp_path: Path) -> None:
    source = make_plugin(tmp_path / "notes", "notes")
    spec = parse_source(f"dir:{source}")
    assert not isinstance(spec, Refused)
    assert spec.kind == "dir"
    assert spec.request == f"dir:{source}"


def test_parse_refuses_options_and_empty() -> None:
    assert isinstance(parse_source(""), Refused)
    assert isinstance(parse_source("--evil"), Refused)


def test_parse_git_with_ref() -> None:
    spec = parse_source("git:https://example.com/acme/notes@main")
    assert not isinstance(spec, Refused)
    assert spec.kind == "git"
    assert spec.value == "https://example.com/acme/notes"
    assert spec.ref == "main"


def test_parse_pypi_source() -> None:
    spec = parse_source("pypi:ctx-notes@1.2.3")
    assert not isinstance(spec, Refused)
    assert spec.kind == "pypi"
    assert spec.value == "ctx-notes"
    assert spec.ref == "1.2.3"


def test_install_dir_links_and_records(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    source = make_plugin(tmp_path / "source" / "notes", "notes")
    root = tmp_path / "root"
    store = PluginStore("test")
    result = install_source(str(source), root=root, store=store)
    assert result.ok, result.message
    assert result.names == ("notes",)
    assert store.get("notes") is not None
    discovered = discover_plugins([root])
    assert [plugin.name for plugin in discovered.plugins] == ["notes"]


def test_remove_dir_unlinks(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    source = make_plugin(tmp_path / "source" / "notes", "notes")
    root = tmp_path / "root"
    store = PluginStore("test")
    install_source(str(source), root=root, store=store)
    removed = remove_source(f"dir:{source}", root=root, store=store)
    assert removed.ok, removed.message
    assert not (root / "notes").exists()
    assert store.get("notes") is None


def test_manager_enable_disable_round_trip(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    source = make_plugin(tmp_path / "source" / "notes", "notes")
    manager = PluginManager("test", cwd=tmp_path)
    result = manager.install(str(source))
    assert result.ok, result.message
    assert [plugin.name for plugin in manager.enabled()] == ["notes"]
    manager.disable("notes")
    assert manager.enabled() == []
    manager.enable("notes")
    assert [plugin.name for plugin in manager.enabled()] == ["notes"]
