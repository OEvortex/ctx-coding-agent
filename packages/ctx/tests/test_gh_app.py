"""GitHub App identity: JWT signing, config, bot committer, repo wiring."""

import base64
import json
import subprocess
from pathlib import Path

import pytest
from ctx.git import gh_app


@pytest.fixture
def app_paths(tmp_path, monkeypatch):
    config = tmp_path / "gh_app" / "config.json"
    bot = tmp_path / "gh_app" / "bot_user_id.json"
    monkeypatch.setattr(gh_app, "_CONFIG_PATH", config)
    monkeypatch.setattr(gh_app, "_BOT_ID_CACHE", bot)
    return config, bot


@pytest.fixture
def pem(tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    path = tmp_path / "app.pem"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return path, key


def config_for(pem_path: Path, **kwargs) -> gh_app.GitHubAppConfig:
    return gh_app.GitHubAppConfig(
        app_id="42", app_slug="ctx-code", pem_path=str(pem_path), **kwargs
    )


class TestConfig:
    def test_round_trip(self, app_paths, pem):
        path, _ = pem
        cfg = config_for(path, push_remote_owner="acme", push_remote_repo="widgets")
        cfg.save()
        loaded = gh_app.GitHubAppConfig.load()
        assert loaded is not None
        assert loaded.app_id == "42"
        assert loaded.app_slug == "ctx-code"
        assert (loaded.push_remote_owner, loaded.push_remote_repo) == ("acme", "widgets")
        assert gh_app.is_configured()

    def test_no_config_means_not_configured(self, app_paths):
        assert gh_app.GitHubAppConfig.load() is None
        assert not gh_app.is_configured()


class TestJWT:
    def test_the_jwt_is_rs256_and_verifies(self, app_paths, pem):
        path, key = pem
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        token = gh_app.make_jwt(config_for(path))
        header_b64, payload_b64, signature_b64 = token.split(".")

        def decode(part: str) -> dict:
            padded = part + "=" * (-len(part) % 4)
            return json.loads(base64.urlsafe_b64decode(padded))

        assert decode(header_b64) == {"alg": "RS256", "typ": "JWT"}
        payload = decode(payload_b64)
        assert payload["iss"] == "42"
        assert payload["exp"] > payload["iat"]

        padded = signature_b64 + "=" * (-len(signature_b64) % 4)
        key.public_key().verify(
            base64.urlsafe_b64decode(padded),
            f"{header_b64}.{payload_b64}".encode(),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )


class TestRemoteParsing:
    @pytest.mark.parametrize(
        "url",
        [
            "git@github.com:acme/widgets.git",
            "https://github.com/acme/widgets.git",
            "https://github.com/acme/widgets",
            "ssh://git@github.com/acme/widgets.git",
        ],
    )
    def test_every_github_remote_shape(self, url):
        assert gh_app.parse_remote(url) == ("acme", "widgets")

    def test_a_non_github_remote_is_not_claimed(self):
        assert gh_app.parse_remote("https://gitlab.com/acme/widgets.git") is None


class TestCommitter:
    def test_identity_uses_the_bot_user_not_the_app_id(self, app_paths, pem, monkeypatch):
        path, _ = pem
        monkeypatch.setattr(gh_app, "get_bot_user_id", lambda cfg, jwt=None: 12345)
        name, email, bot_id = gh_app.committer_identity(config_for(path))
        assert name == "ctx-code[bot]"
        assert email == "12345+ctx-code[bot]@users.noreply.github.com"
        assert bot_id == 12345


class TestRepoWiring:
    def test_configure_repo_targets_the_remote_and_installs_the_helper(
        self, tmp_path, app_paths, pem
    ):
        path, _ = pem
        config_for(path).save()
        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(
            ["git", "remote", "add", "origin", "https://github.com/acme/widgets.git"],
            cwd=repo,
            check=True,
        )

        owner, name = gh_app.configure_repo(repo, token_command="printf TOKEN")
        assert (owner, name) == ("acme", "widgets")

        saved = gh_app.GitHubAppConfig.load()
        assert saved is not None
        assert (saved.push_remote_owner, saved.push_remote_repo) == ("acme", "widgets")

        helpers = subprocess.run(
            ["git", "config", "--get-all", "credential.https://github.com.helper"],
            cwd=repo,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()
        assert helpers[0] == ""
        assert any("printf TOKEN" in helper for helper in helpers)

    def test_configure_repo_without_config_explains(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(
            ["git", "remote", "add", "origin", "git@github.com:acme/widgets.git"],
            cwd=repo,
            check=True,
        )
        with pytest.raises(RuntimeError, match="gh-app setup"):
            gh_app.configure_repo(repo)

    def test_token_for_without_config_explains(self, app_paths):
        with pytest.raises(RuntimeError, match="gh-app setup"):
            gh_app.token_for("acme", "widgets")
