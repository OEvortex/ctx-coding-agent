"""DeepAI browser sign-in: PKCE, exchange fallbacks, and the loopback callback.

The flow is the one the desktop app uses — ``/deepai_code/desktop_auth/`` hands
back a one-time code on ``127.0.0.1:<port>/auth-callback``, and the code is
exchanged (PKCE ``v2`` first, legacy path on 404) for an API key.
"""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from ctx.ai.oauth import deepai


class TestPKCE:
    def test_the_verifier_and_challenge_follow_rfc7636(self):
        verifier, challenge = deepai.new_pkce()
        assert len(verifier) == 43
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        assert challenge == expected.rstrip(b"=").decode()

    def test_the_sign_in_url_carries_state_port_and_the_s256_challenge(self, monkeypatch):
        monkeypatch.delenv("DEEPAI_API_ORIGIN", raising=False)
        url = deepai.sign_in_url("STATE", 34567, "CHAL")
        parsed = urlparse(url)
        assert parsed.hostname == "api.deepai.org"
        assert parsed.path == "/deepai_code/desktop_auth/"
        q = parse_qs(parsed.query)
        assert q["state"] == ["STATE"]
        assert q["port"] == ["34567"]
        assert q["code_challenge"] == ["CHAL"]
        assert q["code_challenge_method"] == ["S256"]

    def test_api2_is_pinned_to_the_primary_host(self, monkeypatch):
        monkeypatch.setenv("DEEPAI_API_ORIGIN", "https://api2.deepai.org")
        assert deepai.sign_in_origin() == "https://api.deepai.org"

    def test_a_custom_origin_is_kept(self, monkeypatch):
        monkeypatch.setenv("DEEPAI_API_ORIGIN", "https://stub.test")
        assert deepai.sign_in_origin() == "https://stub.test"


class TestExchange:
    def _post(self, monkeypatch, responses):
        monkeypatch.delenv("DEEPAI_API_ORIGIN", raising=False)
        monkeypatch.delenv("T3CODE_DEEPAI_API2", raising=False)
        calls: list[tuple[str, dict]] = []

        def fake(url, payload, timeout):
            calls.append((url, dict(payload)))
            return responses.pop(0)

        monkeypatch.setattr(deepai.signin, "_post_json", fake)
        return calls

    def test_v2_returns_the_key(self, monkeypatch):
        calls = self._post(
            monkeypatch, [(200, json.dumps({"api_key": "sk-1", "username": "u"}).encode())]
        )
        assert deepai.exchange_code("code", "verifier")["api_key"] == "sk-1"
        assert [c[0] for c in calls] == [
            "https://api2.deepai.org/deepai_code/desktop_auth/exchange/v2/"
        ]
        assert calls[0][1] == {"code": "code", "code_verifier": "verifier"}

    def test_a_404_on_v2_falls_back_to_the_legacy_exchange(self, monkeypatch):
        calls = self._post(
            monkeypatch, [(404, b""), (200, json.dumps({"api_key": "sk-2"}).encode())]
        )
        assert deepai.exchange_code("code", "verifier")["api_key"] == "sk-2"
        assert [c[0] for c in calls] == [
            "https://api2.deepai.org/deepai_code/desktop_auth/exchange/v2/",
            "https://api2.deepai.org/deepai_code/desktop_auth/exchange/",
        ]
        # The fallback keeps the verifier in the body (the desktop and the Go
        # gateway re-post the same payload; the legacy endpoint ignores it).
        assert calls[1][1]["code_verifier"] == "verifier"

    def test_a_capacity_error_is_retried(self, monkeypatch):
        calls = self._post(
            monkeypatch, [(409, b""), (200, json.dumps({"api_key": "sk-3"}).encode())]
        )
        monkeypatch.setattr(deepai.signin, "_backoff", lambda attempt: None)
        assert deepai.exchange_code("code", "verifier")["api_key"] == "sk-3"
        assert len(calls) == 2

    def test_a_malformed_account_id_is_rejected(self, monkeypatch):
        body = json.dumps({"api_key": "sk-4", "account_id": "007"}).encode()
        self._post(monkeypatch, [(200, body)])
        with pytest.raises(deepai.LoginError):
            deepai.exchange_code("code", "verifier")

    def test_legacy_ids_without_an_account_id_are_rejected(self, monkeypatch):
        body = json.dumps({"api_key": "sk-5", "legacy_account_ids": ["a" * 64]}).encode()
        self._post(monkeypatch, [(200, body)])
        with pytest.raises(deepai.LoginError):
            deepai.exchange_code("code", "verifier")

    def test_a_response_without_a_key_is_rejected(self, monkeypatch):
        self._post(monkeypatch, [(200, b"{}")])
        with pytest.raises(deepai.LoginError):
            deepai.exchange_code("code", "verifier")

    def test_legacy_ids_must_include_the_key_hash(self, monkeypatch):
        body = json.dumps(
            {"api_key": "sk-4", "account_id": "123", "legacy_account_ids": ["a" * 64]}
        ).encode()
        self._post(monkeypatch, [(200, body)])
        with pytest.raises(deepai.LoginError):
            deepai.exchange_code("code", "verifier")

    def test_legacy_ids_with_the_key_hash_are_accepted(self, monkeypatch):
        key = "sk-5"
        body = json.dumps(
            {
                "api_key": key,
                "account_id": "123",
                "legacy_account_ids": [hashlib.sha256(key.encode()).hexdigest()],
            }
        ).encode()
        self._post(monkeypatch, [(200, body)])
        assert deepai.exchange_code("code", "verifier")["api_key"] == key


class TestDeviceSignIn:
    def test_start_returns_the_user_code_and_cli_approval_url(self, monkeypatch):
        monkeypatch.delenv("DEEPAI_API_ORIGIN", raising=False)
        monkeypatch.delenv("T3CODE_DEEPAI_API2", raising=False)

        def fake(url, payload, timeout):
            assert url == "https://api2.deepai.org/deepai_code/device_auth/"
            assert payload == {}
            return (
                200,
                json.dumps(
                    {
                        "device_code": "a" * 32,
                        "user_code": "ABCD-EFGH",
                        "expires_in": 600,
                        "interval": 5,
                    }
                ).encode(),
            )

        monkeypatch.setattr(deepai.signin, "_post_json", fake)
        flow = deepai.start_device_sign_in()
        assert flow.user_code == "ABCD-EFGH"
        assert flow.interval_seconds == 5
        assert flow.expires_in_seconds == 600
        assert flow.url == "https://api.deepai.org/deepai_code/device/?code=ABCD-EFGH"

    def test_poll_maps_pending_and_approved(self, monkeypatch):
        monkeypatch.delenv("DEEPAI_API_ORIGIN", raising=False)
        monkeypatch.delenv("T3CODE_DEEPAI_API2", raising=False)
        responses = [
            (400, json.dumps({"error": "authorization_pending"}).encode()),
            (200, json.dumps({"api_key": "sk-dev", "username": "dev"}).encode()),
        ]
        seen: list[tuple[str, dict]] = []

        def fake(url, payload, timeout):
            seen.append((url, dict(payload)))
            return responses.pop(0)

        monkeypatch.setattr(deepai.signin, "_post_json", fake)
        pending = deepai.poll_device_sign_in("d" * 32)
        assert pending.state == "pending"
        assert pending.credentials is None

        approved = deepai.poll_device_sign_in("d" * 32)
        assert approved.state == "approved"
        assert approved.credentials is not None
        assert approved.credentials["api_key"] == "sk-dev"
        assert approved.credentials["username"] == "dev"
        assert seen[1][0] == "https://api2.deepai.org/deepai_code/device_auth/token/"
        assert seen[1][1] == {"device_code": "d" * 32}

    def test_the_api2_switch_moves_the_exchange_to_the_primary_host(self, monkeypatch):
        monkeypatch.delenv("DEEPAI_API_ORIGIN", raising=False)
        monkeypatch.setenv("T3CODE_DEEPAI_API2", "false")
        calls: list[str] = []

        def fake(url, payload, timeout):
            calls.append(url)
            return 200, json.dumps({"api_key": "sk-1"}).encode()

        monkeypatch.setattr(deepai.signin, "_post_json", fake)
        assert deepai.exchange_code("code", "verifier")["api_key"] == "sk-1"
        assert calls == ["https://api.deepai.org/deepai_code/desktop_auth/exchange/v2/"]


class TestLoopbackLogin:
    def test_the_callback_completes_the_sign_in(self, monkeypatch, tmp_path):
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv("DEEPAI_API_KEY", raising=False)
        monkeypatch.delenv("DEEPAI_API_ORIGIN", raising=False)
        monkeypatch.setattr(deepai.signin, "get_machine_id", lambda: "fp")
        monkeypatch.setattr(deepai.signin, "get_machine_identity", lambda: ("fp", "uuid"))
        monkeypatch.setattr(deepai.credentials, "get_machine_id", lambda: "fp")

        def fake_post(url, payload, timeout):
            assert payload["code"] == "CODE"
            return 200, json.dumps({"api_key": "sk-live", "username": "koul"}).encode()

        monkeypatch.setattr(deepai.signin, "_post_json", fake_post)

        seen: dict[str, str] = {}
        ready = threading.Event()

        def on_url(url: str) -> None:
            seen["url"] = url
            ready.set()

        outcome: dict[str, Any] = {}

        def run() -> None:
            try:
                outcome["result"] = deepai.login(on_auth_url=on_url, timeout=5, open_browser=False)
            except Exception as exc:  # noqa: BLE001
                outcome["error"] = exc

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        assert ready.wait(5), "sign-in URL was never announced"

        query = parse_qs(urlparse(seen["url"]).query)
        port = query["port"][0]
        callback = f"http://127.0.0.1:{port}/auth-callback?code=CODE&state={query['state'][0]}"
        with urllib.request.urlopen(callback, timeout=5) as resp:
            assert resp.status == 200
        worker.join(5)

        assert "error" not in outcome, outcome.get("error")
        assert outcome["result"].message == "signed in as koul"

        creds = deepai.load_deepai_credentials()
        assert creds is not None
        assert creds.api_key == "sk-live"
        assert creds.machine_id == "fp"

    def test_a_state_mismatch_does_not_complete_the_login(self, monkeypatch):
        seen: dict[str, str] = {}
        ready = threading.Event()
        outcome: dict[str, object] = {}

        def run() -> None:
            try:
                deepai.login(
                    on_auth_url=lambda url: (seen.__setitem__("url", url), ready.set()),
                    timeout=1,
                    open_browser=False,
                )
            except Exception as exc:  # noqa: BLE001
                outcome["error"] = exc

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        assert ready.wait(5)
        port = parse_qs(urlparse(seen["url"]).query)["port"][0]
        bad = f"http://127.0.0.1:{port}/auth-callback?code=CODE&state=forged"
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(bad, timeout=5)
        assert excinfo.value.code == 400
        worker.join(5)
        assert isinstance(outcome.get("error"), deepai.LoginError)
