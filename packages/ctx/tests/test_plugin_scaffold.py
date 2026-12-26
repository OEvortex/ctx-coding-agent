from __future__ import annotations

from pathlib import Path

from ctx.plugins.check import check_plugin, has_errors
from ctx.plugins.discover import discover_plugin
from ctx.plugins.scaffold import new_plugin
from ctx.plugins.testkit import test_plugin


def test_scaffold_creates_a_loadable_plugin(tmp_path: Path) -> None:
    folder = new_plugin(tmp_path / "notes", name="notes", description="Notes for a team")
    assert (folder / "ctx.plugin.json").is_file()
    assert (folder / "plugin.py").is_file()
    assert (folder / "README.md").is_file()

    discovery = discover_plugin(folder)
    assert [plugin.name for plugin in discovery.plugins] == ["notes"]
    assert not discovery.problems

    result = test_plugin(folder)
    try:
        assert not result.failures
        assert result.ctx["notes"] == {"title": "notes"}
    finally:
        result.close()


def test_check_reports_missing_entry(tmp_path: Path) -> None:
    folder = tmp_path / "broken"
    folder.mkdir()
    (folder / "ctx.plugin.json").write_text('{"name": "broken"}\n', encoding="utf-8")
    findings = check_plugin(folder)
    assert has_errors(findings)
    assert any("entry module does not exist" in finding.text for finding in findings)


def test_check_passes_a_scaffolded_plugin(tmp_path: Path) -> None:
    folder = new_plugin(tmp_path / "notes", name="notes")
    findings = check_plugin(folder)
    assert not has_errors(findings)


def test_check_flags_incompatible_requirement(tmp_path: Path, monkeypatch) -> None:
    folder = new_plugin(tmp_path / "notes", name="notes")
    manifest = folder / "ctx.plugin.json"
    manifest.write_text(
        '{"name": "notes", "entry": "plugin.py", "requires": ">=99.0.0"}\n', encoding="utf-8"
    )
    monkeypatch.setattr("ctx.plugins.check.VERSION", "2.0.4")
    findings = check_plugin(folder)
    assert has_errors(findings)
    assert any("requires ctx" in finding.text for finding in findings)
