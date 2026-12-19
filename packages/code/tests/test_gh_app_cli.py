"""`vx gh-app` CLI: setup, status and token against a temp config."""

import pytest
from ctx.code.commands import gh_app as cli
from ctx.git import gh_app as lib


@pytest.fixture
def app_paths(tmp_path, monkeypatch):
    config = tmp_path / "gh_app" / "config.json"
    monkeypatch.setattr(lib, "_CONFIG_PATH", config)
    monkeypatch.setattr(lib, "_BOT_ID_CACHE", tmp_path / "gh_app" / "bot.json")
    return config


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
    return path


class TestSetup:
    def test_setup_saves_and_status_reports_it(self, app_paths, pem, capsys):
        assert cli.main(["setup", "--app-id", "42", "--slug", "ctx-code", "--pem", str(pem)]) == 0
        assert app_paths.exists()
        assert cli.main(["status"]) == 0
        out = capsys.readouterr().out
        assert "configured" in out
        assert "ctx-code" in out

    def test_status_without_config_is_a_nonzero_report(self, app_paths, capsys):
        assert cli.main(["status"]) == 1
        assert "not configured" in capsys.readouterr().out

    def test_a_missing_pem_is_refused(self, app_paths, tmp_path):
        assert (
            cli.main(["setup", "--app-id", "1", "--slug", "s", "--pem", str(tmp_path / "x.pem")])
            == 2
        )

    def test_a_bad_pem_is_refused(self, app_paths, tmp_path):
        bad = tmp_path / "bad.pem"
        bad.write_text("not a key")
        assert cli.main(["setup", "--app-id", "1", "--slug", "s", "--pem", str(bad)]) == 2


class TestToken:
    def test_token_without_config_explains(self, app_paths, capsys):
        assert cli.main(["token"]) == 1
        assert "gh-app setup" in capsys.readouterr().err


class TestTokenCommand:
    def test_the_helper_command_names_this_cli(self, monkeypatch):
        monkeypatch.setattr(
            cli.shutil, "which", lambda name: f"/usr/bin/{name}" if name == "vx" else None
        )
        assert cli.token_command() == "/usr/bin/vx gh-app token"
