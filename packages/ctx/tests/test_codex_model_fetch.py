"""Codex lists ``slug`` / ``display_name`` / ``visibility``, not the generic shape.

The generic ``/models`` parser reads ``id`` / ``name`` and dropped every entry,
so a codex refresh wrote an empty cache. The codex fetcher converts the payload
into :class:`FetchedModel` entries directly.
"""

from __future__ import annotations

from ctx.ai import model_fetcher
from ctx.ai.oauth.codex import _codex_fetched_models, _codex_thinking_level_map, codex_auth_headers

PAYLOAD = {
    "models": [
        {
            "slug": "gpt-reserve",
            "display_name": "GPT-Reserve",
            "visibility": "hide",
            "context_window": 272000,
            "input_modalities": ["text", "image"],
            "supported_reasoning_levels": [
                {"effort": "low"},
                {"effort": "medium"},
                {"effort": "high"},
            ],
        },
        {
            "slug": "gpt-5.6-luna",
            "display_name": "GPT-5.6-Luna",
            "visibility": "list",
            "context_window": 272000,
            "input_modalities": ["text", "image"],
            "supported_reasoning_levels": [{"effort": "low"}, {"effort": "max"}],
        },
    ]
}


class TestCodexPayload:
    def test_entries_are_converted(self):
        models = _codex_fetched_models(PAYLOAD)
        assert [m.id for m in models] == ["gpt-reserve", "gpt-5.6-luna"]
        assert [m.name for m in models] == ["GPT-Reserve", "GPT-5.6-Luna"]

    def test_visibility_hide_becomes_hidden(self):
        models = {m.id: m for m in _codex_fetched_models(PAYLOAD)}
        assert models["gpt-reserve"].hidden is True
        assert models["gpt-5.6-luna"].hidden is False

    def test_context_window_and_images(self):
        first = _codex_fetched_models(PAYLOAD)[0]
        assert first.context_length == 272000
        assert first.supports_images is True

    def test_thinking_levels_map(self):
        first = _codex_fetched_models(PAYLOAD)[0]
        assert first.supports_thinking is True
        assert first.thinking_level_map is not None
        assert first.thinking_level_map["low"] == "low"
        assert first.thinking_level_map["high"] == "high"
        # A level the model does not publish is explicitly unsupported.
        assert first.thinking_level_map["max"] is None

    def test_unknown_effort_tier_is_kept(self):
        mapping = _codex_thinking_level_map({"supported_reasoning_levels": [{"effort": "ultra"}]})
        assert mapping is not None
        assert mapping["ultra"] == "ultra"

    def test_empty_payload(self):
        assert _codex_fetched_models({}) == []
        assert _codex_fetched_models({"models": []}) == []

    def test_entries_without_a_slug_are_dropped(self):
        models = _codex_fetched_models({"models": [{"display_name": "No Slug"}]})
        assert models == []


class TestCodexRefresh:
    def test_custom_fetcher_reads_the_payload(self, monkeypatch):
        """The bug this fixes: a codex refresh wrote an empty cache."""
        import ctx.ai.oauth.codex as codex

        monkeypatch.setattr("ctx.ai.oauth._fetch.run_in_thread", lambda coro: PAYLOAD)
        models = codex._fetch_codex_models(None)
        assert [m.id for m in models] == ["gpt-reserve", "gpt-5.6-luna"]

    def test_spec_writes_the_cache(self, monkeypatch):
        from ctx.ai.oauth._fetch import fetch_models
        from ctx.ai.oauth.codex import MODEL_FETCH_SPEC
        from ctx.ai.provider_catalog import get

        written: list = []
        monkeypatch.setattr(
            "ctx.ai.oauth._fetch._write_cache",
            lambda slug, models, cooldown: written.append((slug, len(models), cooldown)),
        )
        monkeypatch.setattr("ctx.ai.oauth._fetch.run_in_thread", lambda coro: PAYLOAD)

        models = fetch_models(MODEL_FETCH_SPEC, get("codex"))
        assert len(models) == 2
        assert written == [("codex", 2, 60)]


class TestCodexAuth:
    def test_oauth_token_wins_over_env(self, monkeypatch):
        import ctx.ai.oauth.codex as codex

        monkeypatch.setenv("OPENAI_API_KEY", "sk-env-should-not-win")
        monkeypatch.setattr(codex, "get_valid_codex_token_sync", lambda: "oauth-token")
        headers = codex_auth_headers()
        assert headers is not None
        assert headers["Authorization"] == "Bearer oauth-token"

    def test_no_token_means_no_headers(self, monkeypatch):
        import ctx.ai.oauth.codex as codex

        monkeypatch.setattr(codex, "get_valid_codex_token_sync", lambda: None)
        assert codex_auth_headers() is None

    def test_resolve_api_key_has_no_codex_branch(self):
        """The codex special case moved into the spec's auth."""
        import inspect

        source = inspect.getsource(model_fetcher._resolve_api_key)
        assert "codex" not in source
