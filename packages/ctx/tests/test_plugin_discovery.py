from __future__ import annotations

from pathlib import Path

from ctx.plugins.discover import (
    PluginRoot,
    Selection,
    discover_plugin,
    discover_plugins,
    load_plugin,
)
from ctx.plugins.manifest import Manifest, is_plugin_name, write_manifest

PLUGIN_SOURCE = """\
from ctx.plugins import plugin


@plugin(name="{name}")
def apply(ctx, config):
    ctx.provide("{key}", "ok")


PLUGIN = apply
"""


def make_plugin(folder: Path, name: str, *, service_key: str = "probe") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    write_manifest(folder, Manifest(name=name, description="a test plugin"))
    (folder / "plugin.py").write_text(
        PLUGIN_SOURCE.format(name=name, key=service_key), encoding="utf-8"
    )
    return folder


def test_plugin_name_rules() -> None:
    assert is_plugin_name("notes")
    assert is_plugin_name("acme-suite/polls")
    assert is_plugin_name("@acme/polls")
    assert not is_plugin_name("")
    assert not is_plugin_name("has space")
    assert not is_plugin_name("/leading")


def test_discovers_a_folder_plugin(tmp_path: Path) -> None:
    make_plugin(tmp_path / "notes", "notes")
    discovery = discover_plugins([tmp_path])
    assert [plugin.name for plugin in discovery.plugins] == ["notes"]
    assert not discovery.problems
    plugin = discovery.plugins[0]
    assert plugin.entry == tmp_path / "notes" / "plugin.py"
    spec = load_plugin(plugin)
    assert spec.name == "notes"


def test_discovers_a_single_file_plugin(tmp_path: Path) -> None:
    (tmp_path / "hello.plugin.py").write_text(
        PLUGIN_SOURCE.format(name="hello", key="probe"), encoding="utf-8"
    )
    discovery = discover_plugins([tmp_path])
    assert [plugin.name for plugin in discovery.plugins] == ["hello"]
    assert discovery.plugins[0].single_file


def test_missing_entry_is_a_problem(tmp_path: Path) -> None:
    folder = tmp_path / "broken"
    folder.mkdir()
    write_manifest(folder, Manifest(name="broken"))
    discovery = discover_plugins([tmp_path])
    assert not discovery.plugins
    assert any("no plugin entry" in problem.text for problem in discovery.problems)


def test_repository_with_pyproject_listing(tmp_path: Path) -> None:
    repo = tmp_path / "suite"
    make_plugin(repo / "polls", "polls")
    (repo / "pyproject.toml").write_text('[tool.ctx]\nplugins = ["polls"]\n', encoding="utf-8")
    discovery = discover_plugins([tmp_path])
    assert [plugin.name for plugin in discovery.plugins] == ["suite/polls"]


def test_same_stack_shadows_instead_of_colliding(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    make_plugin(first / "notes", "notes")
    make_plugin(second / "notes", "notes")
    discovery = discover_plugins([PluginRoot(first, stack="ctx"), PluginRoot(second, stack="ctx")])
    assert [plugin.name for plugin in discovery.plugins] == ["notes"]
    assert len(discovery.shadowed) == 1
    assert not discovery.problems


def test_duplicate_across_stacks_is_a_problem(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    make_plugin(first / "notes", "notes")
    make_plugin(second / "notes", "notes")
    discovery = discover_plugins([first, second])
    assert len(discovery.plugins) == 1
    assert any("duplicate plugin name" in problem.text for problem in discovery.problems)


def test_select_excludes_a_plugin(tmp_path: Path) -> None:
    make_plugin(tmp_path / "notes", "notes")
    make_plugin(tmp_path / "other", "other")

    def select(found):
        return {"other": Selection(kind="exclude", reason="turn it off")}

    discovery = discover_plugins([tmp_path], select=select)
    assert [plugin.name for plugin in discovery.plugins] == ["notes"]
    assert [plugin.name for plugin, _reason in discovery.excluded] == ["other"]


def test_discover_plugin_folder_alone(tmp_path: Path) -> None:
    folder = make_plugin(tmp_path / "notes", "notes")
    discovery = discover_plugin(folder)
    assert [plugin.name for plugin in discovery.plugins] == ["notes"]
    assert not discovery.problems
