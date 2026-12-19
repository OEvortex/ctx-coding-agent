"""Trailer attribution: a managed commit-msg hook that chains and restores."""

import os
import subprocess

import pytest
from ctx.git import attribution


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def commit(repo, message="msg", env=None):
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=T",
            "-c",
            "user.email=t@example.com",
            "commit",
            "--allow-empty",
            "-q",
            "-m",
            message,
        ],
        cwd=repo,
        check=True,
        env=env,
    )
    return subprocess.run(
        ["git", "log", "-1", "--format=%B"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout


class TestTrailerText:
    def test_append_is_idempotent(self):
        once = attribution.append_trailer("subject")
        assert once.endswith(attribution.DEFAULT_TRAILER + "\n")
        assert attribution.append_trailer(once) == once

    def test_the_trailer_is_its_own_paragraph(self):
        message = attribution.append_trailer("subject\n\nbody")
        assert "\n\nCo-Authored-By:" in message

    def test_another_coauthor_does_not_suppress_ours(self):
        original = "subject\n\nCo-Authored-By: Someone <s@example.com>\n"
        result = attribution.append_trailer(original)
        assert "Someone <s@example.com>" in result
        assert attribution.DEFAULT_TRAILER in result


class TestDefaultTrailer:
    def test_no_app_uses_the_static_line(self, monkeypatch):
        from ctx.git import gh_app

        monkeypatch.setattr(
            gh_app, "GitHubAppConfig", type("C", (), {"load": staticmethod(lambda: None)})
        )
        assert attribution.default_trailer() == attribution.DEFAULT_TRAILER

    def test_a_configured_app_signs_with_its_bot_identity(self, monkeypatch):
        from types import SimpleNamespace

        from ctx.git import gh_app

        cfg = SimpleNamespace(commit_as_bot=True)
        monkeypatch.setattr(
            gh_app, "GitHubAppConfig", type("C", (), {"load": staticmethod(lambda: cfg)})
        )
        monkeypatch.setattr(
            gh_app,
            "committer_identity",
            lambda cfg: ("ctx-agent[bot]", "7+ctx-agent[bot]@users.noreply.github.com", 7),
        )
        assert attribution.default_trailer() == (
            "Co-Authored-By: ctx-agent[bot] <7+ctx-agent[bot]@users.noreply.github.com>"
        )

    def test_a_failing_identity_falls_back(self, monkeypatch):
        from types import SimpleNamespace

        from ctx.git import gh_app

        cfg = SimpleNamespace(commit_as_bot=True)
        monkeypatch.setattr(
            gh_app, "GitHubAppConfig", type("C", (), {"load": staticmethod(lambda: cfg)})
        )

        def boom(cfg):
            raise RuntimeError("api down")

        monkeypatch.setattr(gh_app, "committer_identity", boom)
        assert attribution.default_trailer() == attribution.DEFAULT_TRAILER


class TestHook:
    def test_install_writes_an_executable_managed_hook(self, repo):
        hook = attribution.install_hook(repo)
        assert hook.exists()
        assert hook.stat().st_mode & 0o111
        assert attribution.is_managed(hook)
        assert attribution.hook_status(repo) == "installed"

    def test_a_commit_gets_the_trailer(self, repo):
        attribution.install_hook(repo, "Co-Authored-By: Test Bot <bot@example.com>")
        assert "Co-Authored-By: Test Bot <bot@example.com>" in commit(repo)

    def test_the_trailer_is_not_duplicated(self, repo):
        attribution.install_hook(repo)
        commit(repo)
        message = commit(repo, f"second\n\n{attribution.DEFAULT_TRAILER}")
        assert message.count(attribution.DEFAULT_TRAILER) == 1

    def test_an_existing_hook_is_chained_not_clobbered(self, repo):
        hooks = attribution.hooks_dir(repo)
        hooks.mkdir(parents=True, exist_ok=True)
        witness = repo / "ran.txt"
        foreign = hooks / "commit-msg"
        foreign.write_text(f"#!/bin/sh\necho ran > {witness}\n")
        foreign.chmod(0o755)

        attribution.install_hook(repo)
        assert (hooks / "commit-msg.pre-ctx").exists()
        message = commit(repo)
        assert witness.exists()
        assert attribution.DEFAULT_TRAILER in message

    def test_install_twice_does_not_chain_itself(self, repo):
        attribution.install_hook(repo)
        attribution.install_hook(repo)
        assert not (attribution.hooks_dir(repo) / "commit-msg.pre-ctx").exists()

    def test_remove_restores_the_chained_hook(self, repo):
        hooks = attribution.hooks_dir(repo)
        hooks.mkdir(parents=True, exist_ok=True)
        foreign = hooks / "commit-msg"
        foreign.write_text("#!/bin/sh\nexit 0\n")
        foreign.chmod(0o755)
        attribution.install_hook(repo)

        assert attribution.remove_hook(repo)
        assert foreign.exists()
        assert not attribution.is_managed(foreign)
        assert not (hooks / "commit-msg.pre-ctx").exists()

    def test_opt_out_env_disables_the_trailer(self, repo):
        attribution.install_hook(repo)
        env = {**os.environ, "CTX_ATTRIBUTION": "0"}
        assert attribution.DEFAULT_TRAILER not in commit(repo, env=env)
