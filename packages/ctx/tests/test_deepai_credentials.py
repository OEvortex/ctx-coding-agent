"""DeepAI credential mapping: env token, CTX cache, and the CLI's DAS1 account."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from ctx.ai.oauth import deepai
from ctx.ai.oauth.deepai import credentials as creds_mod


def _das1(payload: dict) -> bytes:
    key = hashlib.sha256(b"deepai-code saved secret v1").digest()
    iv = os.urandom(12)
    sealed = AESGCM(key).encrypt(iv, json.dumps(payload).encode(), None)
    return b"DAS1" + iv + sealed[-16:] + sealed[:-16]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("DEEPAI_CODE_TOKEN", raising=False)
    monkeypatch.delenv("DEEPAI_API_KEY", raising=False)
    monkeypatch.delenv("DEEPAI_API_ORIGIN", raising=False)
    monkeypatch.delenv("T3CODE_HOME", raising=False)
    monkeypatch.delenv("DEEPAI_CODE_HOME", raising=False)
    monkeypatch.setattr(creds_mod, "get_machine_id", lambda: "fp")
    monkeypatch.setattr(creds_mod, "get_machine_identity", lambda: ("fp", "uuid"))
    yield


def _write_cli_secret(tmp_path: Path, payload: bytes) -> Path:
    path = tmp_path / ".deepai-code" / "userdata" / "secrets" / "deepai-account.bin"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


class TestCliAccount:
    def test_a_das1_account_is_decrypted(self, tmp_path):
        _write_cli_secret(
            tmp_path, _das1({"apiKey": "uuid-key", "username": "alice", "isPro": True})
        )
        creds = deepai.load_deepai_credentials()
        assert creds is not None
        assert creds.api_key == "uuid-key"
        assert creds.username == "alice"
        assert creds.is_pro is True
        assert creds.machine_id == "fp"

    def test_plaintext_json_from_older_builds_still_loads(self, tmp_path):
        _write_cli_secret(tmp_path, json.dumps({"apiKey": "old-key", "username": "bob"}).encode())
        creds = deepai.load_deepai_credentials()
        assert creds is not None
        assert creds.api_key == "old-key"
        assert creds.username == "bob"

    def test_t3code_home_overrides_the_default_cli_directory(self, tmp_path, monkeypatch):
        custom = tmp_path / "cli-home"
        secret = custom / "userdata" / "secrets" / "deepai-account.bin"
        secret.parent.mkdir(parents=True)
        secret.write_bytes(_das1({"apiKey": "custom-key", "username": "carol"}))
        monkeypatch.setenv("T3CODE_HOME", str(custom))

        custom_creds = deepai.load_deepai_credentials()
        assert custom_creds is not None
        assert custom_creds.api_key == "custom-key"

    def test_das2_and_das3_need_a_key_this_process_does_not_have(self, tmp_path):
        _write_cli_secret(tmp_path, b"DAS3" + b"\x00" * 80)
        assert deepai.load_deepai_credentials() is None


class TestPrecedence:
    def test_the_cli_token_env_wins_over_the_cache_and_the_saved_account(
        self, tmp_path, monkeypatch
    ):
        cache = tmp_path / ".ctx" / "deepai_auth.json"
        cache.parent.mkdir(parents=True)
        cache.write_text(json.dumps({"api_key": "cached-key"}), encoding="utf-8")
        _write_cli_secret(tmp_path, _das1({"apiKey": "cli-key"}))
        monkeypatch.setenv("DEEPAI_CODE_TOKEN", "env-key")

        env_creds = deepai.load_deepai_credentials()
        assert env_creds is not None
        assert env_creds.api_key == "env-key"

    def test_the_ctx_cache_beats_the_cli_account(self, tmp_path):
        cache = tmp_path / ".ctx" / "deepai_auth.json"
        cache.parent.mkdir(parents=True)
        cache.write_text(
            json.dumps({"api_key": "cached-key", "username": "cache-user"}), encoding="utf-8"
        )
        _write_cli_secret(tmp_path, _das1({"apiKey": "cli-key"}))

        creds = deepai.load_deepai_credentials()
        assert creds is not None
        assert creds.api_key == "cached-key"
        assert creds.username == "cache-user"

    def test_legacy_api_key_env_still_works(self, monkeypatch):
        monkeypatch.setenv("DEEPAI_API_KEY", "legacy-env-key")
        legacy_creds = deepai.load_deepai_credentials()
        assert legacy_creds is not None
        assert legacy_creds.api_key == "legacy-env-key"
