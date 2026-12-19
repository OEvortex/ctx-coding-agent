"""`vx attribution` CLI over a temp repo."""

import subprocess

import pytest
from ctx.code.commands import attribution as cli
from ctx.git import attribution


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def test_install_status_remove(repo, capsys):
    trailer = "Co-Authored-By: X <x@example.com>"
    assert cli.main(["install", "--path", str(repo), "--trailer", trailer]) == 0
    assert attribution.hook_path(repo).exists()
    assert cli.main(["status", "--path", str(repo)]) == 0
    assert "installed" in capsys.readouterr().out
    assert cli.main(["remove", "--path", str(repo)]) == 0
    assert not attribution.hook_path(repo).exists()


def test_a_path_outside_a_repo_fails(tmp_path, capsys):
    assert cli.main(["status", "--path", str(tmp_path)]) == 1
    assert "not a git repository" in capsys.readouterr().err.lower()


class TestApplyPreference:
    @pytest.fixture(autouse=True)
    def _prefs(self, tmp_path, monkeypatch):
        from ctx.code import prefs
        from ctx.core import store

        monkeypatch.setattr(store, "db_path", lambda: tmp_path / "ctx.db")
        monkeypatch.setattr(prefs, "_LEGACY_CHECKED", False)
        return prefs

    def test_installs_by_default_and_follows_the_toggle(self, repo, _prefs, monkeypatch):
        monkeypatch.chdir(repo)
        assert cli.apply_preference() == ""
        assert attribution.hook_path(repo).exists()

        _prefs.set_attribution_enabled(False)
        assert cli.apply_preference() == ""
        assert not attribution.hook_path(repo).exists()

        _prefs.set_attribution_enabled(True)
        assert cli.apply_preference() == ""
        assert attribution.hook_path(repo).exists()

    def test_an_explicit_value_wins_over_the_toggle(self, repo, _prefs, monkeypatch):
        monkeypatch.chdir(repo)
        assert cli.apply_preference(False) == ""
        assert not attribution.hook_path(repo).exists()
        assert _prefs.attribution_enabled() is True

    def test_outside_a_repo_it_reports_instead_of_raising(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        assert "not a git repository" in cli.apply_preference().lower()
