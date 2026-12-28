"""Agentastic guest provider: metadata, token lifecycle and model parsing."""

from __future__ import annotations

import json
import threading
import time

import pytest
from ctx.ai.oauth import agentastic
from ctx.ai.oauth.dynamic import get_dynamic_api_key
from ctx.ai.provider_catalog import get as get_provider
from ctx.ai.provider_catalog import is_oauth_provider
from ctx.ai.sdk.base import GenerationConfig, Message
from ctx.ai.sdk.openai_responses import OpenAIResponsesSDK


async def _unexpected_http(*args, **kwargs):
    raise AssertionError("unexpected HTTP request")


async def _fixed_anon_key(*args, **kwargs):
    return "anon-key"


@pytest.fixture(autouse=True)
def _reset_agentastic_caches(monkeypatch, tmp_path):
    monkeypatch.setattr(agentastic, "_anon_key_cache", None)
    monkeypatch.setattr(agentastic, "_installation_id", None)
    monkeypatch.setattr(agentastic, "_anon_discovery_error", None)
    monkeypatch.setattr(agentastic, "_anon_discovery_retry_at", 0.0)
    monkeypatch.setattr(agentastic, "get_config_dir", lambda: tmp_path / "cfg")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("AGENTASTIC_AUTH_FILE", raising=False)
    for name in (
        "AGENTASTIC_API_KEY",
        "AGENTASTIC_ACCESS_TOKEN",
        "AGENTASTIC_OAUTH_ACCESS_TOKEN",
        "AGENTASTIC_ANON_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


class TestCatalog:
    def test_agentastic_is_a_builtin_oauth_provider(self):
        info = get_provider("agentastic")
        assert info is not None
        assert info.base_url == "https://api.agentastic.ai/v1"
        assert info.api == "openai-responses"
        assert "agentastic:particle" in info.known_models
        assert "agentastic:free" in info.known_models
        assert is_oauth_provider("agentastic")
        ua = info.headers["User-Agent"]
        assert ua == agentastic.agentastic_user_agent()
        assert ua.startswith("agentastic_exec/0.28.0 (")
        assert "(ctx)" not in ua

    def test_normalize_filters_inaccessible_and_maps_fields(self):
        raw = [
            {
                "id": "agentastic:particle",
                "label": "Particle 1 (free)",
                "kind": "agent",
                "access_tier": "free",
                "accessible": True,
                "in_catalog": True,
                "context_length": 1048576,
                "output_max_tokens": 128000,
                "supports_vision": True,
                "reasoning_efforts": ["none", "low", "high", "max"],
                "capabilities": ["chat", "vision", "agent", "thinking"],
            },
            {
                "id": "agentastic:agent",
                "label": "Agentastic",
                "kind": "agent",
                "access_tier": "premium",
                "accessible": False,
                "context_length": 1000000,
            },
            {
                "id": "agentastic:free",
                "label": "Agentastic Free",
                "kind": "chat",
                "access_tier": "free",
                "accessible": True,
                "in_catalog": True,
                "context_length": 1048576,
                "output_max_tokens": 16384,
                "supports_vision": True,
            },
        ]
        models = {m["id"]: m for m in agentastic.normalize_agentastic_models(raw)}
        assert set(models) == {"agentastic:particle", "agentastic:free"}
        particle = models["agentastic:particle"]
        assert particle["name"] == "Particle 1 (free)"
        assert particle["max_completion_tokens"] == 128000
        assert particle["input_modalities"] == ["text", "image"]
        assert particle["is_free"] is True
        assert particle["reasoning_options"] == [
            {"type": "effort", "values": ["none", "low", "high", "max"]}
        ]
        free = models["agentastic:free"]
        assert free["max_completion_tokens"] == 16384
        assert free["is_free"] is True


class TestCredentials:
    def test_login_creates_and_saves_a_guest_session(self, monkeypatch):
        monkeypatch.setattr(agentastic, "_discover_anon_key", _fixed_anon_key)

        async def fake_http(url, *, method="GET", payload=None, headers=None, timeout=None):
            assert url.endswith("/signup")
            assert method == "POST"
            assert payload == {"data": {}, "gotrue_meta_security": {}}
            assert headers is not None
            assert headers["apikey"] == "anon-key"
            return (
                200,
                json.dumps(
                    {
                        "access_token": "A1",
                        "refresh_token": "R1",
                        "expires_in": 60000,
                        "user": {"id": "user-1", "is_anonymous": True},
                    }
                ),
            )

        monkeypatch.setattr(agentastic, "_http_request_async", fake_http)
        creds = agentastic.login()
        assert creds.access == "A1"
        assert creds.refresh == "R1"
        assert creds.user_id == "user-1"
        assert creds.is_guest is True
        assert not agentastic.is_agentastic_logged_in()
        assert agentastic.load_agentastic_credentials() is None
        loaded = agentastic.load_agentastic_guest_credentials()
        assert loaded is not None
        assert loaded.access == "A1"
        assert loaded.message == "guest session ready (free models)"

    def test_refresh_rotates_tokens_and_saves_them(self, monkeypatch):
        creds = agentastic.AgentasticCredentials(
            access="A1", refresh="R1", expires=0, anon_key="anon-key"
        )
        agentastic.save_agentastic_credentials(creds)
        seen = {}

        async def fake_http(url, *, method="GET", payload=None, headers=None, timeout=None):
            seen["url"] = url
            seen["payload"] = payload
            return (
                200,
                json.dumps({"access_token": "A2", "refresh_token": "R2", "expires_in": 60000}),
            )

        monkeypatch.setattr(agentastic, "_http_request_async", fake_http)
        refreshed = agentastic.refresh_agentastic_token_sync(creds)
        assert refreshed.access == "A2"
        assert refreshed.refresh == "R2"
        assert seen["url"].endswith("/token?grant_type=refresh_token")
        assert seen["payload"] == {"refresh_token": "R1"}
        reloaded = agentastic.load_agentastic_guest_credentials()
        assert reloaded is not None
        assert reloaded.access == "A2"

    def test_sync_token_auto_logs_in_when_no_session_exists(self, monkeypatch):
        monkeypatch.setattr(agentastic, "_discover_anon_key", _fixed_anon_key)

        async def fake_http(url, *, method="GET", payload=None, headers=None, timeout=None):
            return (
                200,
                json.dumps(
                    {
                        "access_token": "AUTO",
                        "refresh_token": "R",
                        "expires_in": 60000,
                        "user": {"id": "u", "is_anonymous": True},
                    }
                ),
            )

        monkeypatch.setattr(agentastic, "_http_request_async", fake_http)
        assert agentastic.get_valid_agentastic_token_sync() == "AUTO"
        assert get_dynamic_api_key("agentastic") == "AUTO"
        assert agentastic.load_agentastic_credentials() is None
        assert agentastic.load_agentastic_guest_credentials() is not None
        assert not agentastic.is_agentastic_logged_in()

    def test_clear_removes_saved_credentials(self, tmp_path):
        agentastic.save_agentastic_credentials(
            agentastic.AgentasticCredentials(access="A", refresh="R", expires=1, is_guest=False)
        )
        assert agentastic.is_agentastic_logged_in()
        agentastic.clear_agentastic_credentials()
        assert not agentastic.is_agentastic_logged_in()

    def test_real_login_from_native_auth_wins_over_guest(self, monkeypatch, tmp_path):
        native_path = tmp_path / "home" / ".config" / "agentastic" / "config" / "auth.json"
        native_path.parent.mkdir(parents=True)
        native_path.write_text(
            json.dumps(
                {
                    "user": {
                        "id": "real-user",
                        "email": "real@example.com",
                        "is_anonymous": False,
                        "account_kind": "signed_in",
                    },
                    "tokens": {
                        "access_token": "REAL_TOKEN",
                        "refresh_token": "REAL_REFRESH",
                        "expires_at": int(__import__("time").time()) + 3600,
                    },
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(
            agentastic, "_login_guest_sync", lambda: (_ for _ in ()).throw(AssertionError)
        )
        assert agentastic.is_agentastic_logged_in()
        assert agentastic.get_valid_agentastic_token_sync() == "REAL_TOKEN"
        creds = agentastic.login()
        assert creds.access == "REAL_TOKEN"
        assert creds.is_guest is False
        assert creds.user_id == "real-user"
        assert creds.message == "signed in with Agentastic account"
        saved = agentastic.load_agentastic_credentials()
        assert saved is not None
        assert saved.access == "REAL_TOKEN"


class TestAuthResilience:
    def test_fallback_chain_respects_the_overall_deadline(self, monkeypatch):
        clock = {"now": 1000.0}
        monkeypatch.setattr(agentastic.time, "monotonic", lambda: clock["now"])
        monkeypatch.setattr(agentastic, "_AUTH_CHAIN_DEADLINE", 5.0)
        monkeypatch.setattr(
            agentastic,
            "_auth_bases",
            lambda: ["https://a.test", "https://b.test", "https://c.test"],
        )
        calls = []

        async def fake_http(url, *, method="GET", payload=None, headers=None, timeout=None):
            calls.append((url, timeout))
            clock["now"] += 5.0
            raise TimeoutError("timed out")

        monkeypatch.setattr(agentastic, "_http_request_async", fake_http)
        creds = agentastic.AgentasticCredentials(
            access="A", refresh="R", expires=0, anon_key="anon-key"
        )
        with pytest.raises(RuntimeError, match="timed out"):
            agentastic.refresh_agentastic_token_sync(creds)
        assert len(calls) == 1
        assert calls[0][1] == 5.0

    def test_failed_discovery_is_negatively_cached(self, monkeypatch):
        clock = {"now": 1000.0}
        monkeypatch.setattr(agentastic.time, "monotonic", lambda: clock["now"])
        monkeypatch.setattr(agentastic, "_ANON_DISCOVERY_COOLDOWN", 60.0)
        calls = []

        async def fake_http(url, *, method="GET", payload=None, headers=None, timeout=None):
            calls.append(url)
            raise OSError("offline")

        monkeypatch.setattr(agentastic, "_http_request_async", fake_http)
        with pytest.raises(RuntimeError, match="Could not discover"):
            agentastic.discover_anon_key()
        with pytest.raises(RuntimeError, match="recent failure"):
            agentastic.discover_anon_key()
        assert len(calls) == 1
        clock["now"] += 61.0
        with pytest.raises(RuntimeError, match="Could not discover"):
            agentastic.discover_anon_key()
        assert len(calls) == 2

    def test_discovery_reuses_the_key_from_a_saved_session(self, monkeypatch):
        agentastic.save_agentastic_credentials(
            agentastic.AgentasticCredentials(
                access="A", refresh="R", expires=0, anon_key="saved-anon-key"
            )
        )
        monkeypatch.setattr(agentastic, "_http_request_async", _unexpected_http)
        assert agentastic.discover_anon_key() == "saved-anon-key"

    def test_concurrent_refresh_rotates_the_token_once(self, monkeypatch):
        creds = agentastic.AgentasticCredentials(
            access="A1", refresh="R1", expires=0, anon_key="anon-key"
        )
        agentastic.save_agentastic_credentials(creds)
        calls = []
        first_started = threading.Event()

        async def fake_http(url, *, method="GET", payload=None, headers=None, timeout=None):
            calls.append(payload)
            first_started.set()
            time.sleep(0.05)
            return (
                200,
                json.dumps({"access_token": "A2", "refresh_token": "R2", "expires_in": 60000}),
            )

        monkeypatch.setattr(agentastic, "_http_request_async", fake_http)
        results = []
        errors = []

        def worker() -> None:
            try:
                results.append(agentastic.refresh_agentastic_token_sync(creds))
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        first = threading.Thread(target=worker)
        second = threading.Thread(target=worker)
        first.start()
        assert first_started.wait(2)
        second.start()
        first.join(2)
        second.join(2)
        assert errors == []
        assert len(calls) == 1
        assert {refreshed.access for refreshed in results} == {"A2"}

    @pytest.mark.asyncio
    async def test_prewarm_offloads_and_warms_the_sync_lookup(self, monkeypatch):
        monkeypatch.setattr(agentastic, "_discover_anon_key", _fixed_anon_key)
        thread_names = []

        async def fake_http(url, *, method="GET", payload=None, headers=None, timeout=None):
            thread_names.append(threading.current_thread().name)
            return (
                200,
                json.dumps(
                    {
                        "access_token": "WARM",
                        "refresh_token": "R",
                        "expires_in": 60000,
                        "user": {"id": "u", "is_anonymous": True},
                    }
                ),
            )

        monkeypatch.setattr(agentastic, "_http_request_async", fake_http)
        assert await agentastic.prewarm_agentastic_credentials() == "WARM"
        assert thread_names and thread_names[0] != threading.main_thread().name
        monkeypatch.setattr(agentastic, "_http_request_async", _unexpected_http)
        assert agentastic.get_valid_agentastic_token_sync() == "WARM"


class TestResponsesRequest:
    def _sdk(self) -> OpenAIResponsesSDK:
        return OpenAIResponsesSDK(
            api_key="guest-token",
            base_url="https://api.agentastic.ai/v1",
            provider_slug="agentastic",
            session_id="sess-123",
        )

    def test_payload_carries_guest_metadata(self):
        body = self._sdk()._build_payload(
            [Message(role="user", content="hi")], GenerationConfig(model="agentastic:particle")
        )
        meta = body["client_metadata"]
        assert meta["session_id"] == "sess-123"
        assert meta["thread_id"] == "sess-123"
        assert meta["originator"] == "agentastic_exec"
        turn_meta = json.loads(meta["x-codex-turn-metadata"])
        assert turn_meta["thread_id"] == "sess-123"
        assert turn_meta["turn_id"] == meta["turn_id"]
        assert turn_meta["model"] == "agentastic:particle"

    def test_headers_identify_the_conversation(self):
        sdk = self._sdk()
        headers = sdk._base_headers()
        assert headers["session-id"] == "sess-123"
        assert headers["thread-id"] == "sess-123"
        assert headers["Accept"] == "text/event-stream"
        assert headers["originator"] == "agentastic_exec"
        body = sdk._build_payload(
            [Message(role="user", content="hi")], GenerationConfig(model="agentastic:particle")
        )
        merged = sdk._with_agentastic_headers(body, None)
        assert merged is not None
        assert merged["x-codex-turn-metadata"] == body["client_metadata"]["x-codex-turn-metadata"]
        assert merged["x-codex-window-id"] == "sess-123:0"

    def test_other_providers_do_not_get_agentastic_metadata(self):
        sdk = OpenAIResponsesSDK(
            api_key="k", base_url="https://example.test/v1", provider_slug="gw"
        )
        body = sdk._build_payload(
            [Message(role="user", content="hi")], GenerationConfig(model="m")
        )
        assert "client_metadata" not in body
        assert "session-id" not in sdk._base_headers()
