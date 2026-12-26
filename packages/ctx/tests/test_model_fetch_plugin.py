"""The model-fetch seam: ``ctx.models`` overrides, routing, and discovery.

A provider's oauth module owns its spec through ``_fetch.model()``, which
registers it by slug. ``ctx.models`` holds per-composition overrides only, so
a provider works without a mounted host and a composition can still swap one
listing out.
"""

from __future__ import annotations

from ctx.ai import model_fetcher
from ctx.ai.model_cache import FetchedModel
from ctx.ai.oauth._fetch import ModelFetchSpec
from ctx.ai.provider_catalog import get as get_provider
from ctx.ai.provider_catalog import register_custom_provider
from ctx.plugins.builtins import BASE
from ctx.plugins.host import PluginHost
from ctx.plugins.services import ModelFetchService


class TestRegistry:
    def test_register_and_get(self):
        service = ModelFetchService()
        spec = ModelFetchSpec(slug="demo")
        assert service.register(spec) is spec
        assert service.get("demo") is spec

    def test_slugs_sorted(self):
        service = ModelFetchService()
        service.register(ModelFetchSpec(slug="zeta"))
        service.register(ModelFetchSpec(slug="alpha"))
        assert service.slugs() == ["alpha", "zeta"]

    def test_unregister_removes(self):
        service = ModelFetchService()
        service.register(ModelFetchSpec(slug="demo"))
        service.unregister("demo")
        assert service.get("demo") is None
        # Unregistering an unknown slug is a no-op, not an error.
        service.unregister("nope")

    def test_reset(self):
        service = ModelFetchService()
        service.register(ModelFetchSpec(slug="demo"))
        service.reset()
        assert service.slugs() == []


class TestBuiltinSpecs:
    def test_every_oauth_provider_registers_its_spec(self, monkeypatch):
        monkeypatch.setattr("ctx.plugins.bootstrap.active_context", lambda: None)
        slugs = {"agentastic", "cline", "codex", "deepai", "devin", "github-copilot"}
        for slug in slugs:
            spec = model_fetcher._spec_for(get_provider(slug))
            assert spec is not None, slug
            assert spec.slug == slug

    def test_base_mounts_the_override_registry(self):
        host = PluginHost(BASE)
        ctx = host.mount()
        try:
            assert isinstance(ctx.models, ModelFetchService)
            assert ctx.models.slugs() == []
        finally:
            host.dispose()


class TestRouting:
    def _provider(self, slug: str):
        register_custom_provider(
            slug,
            display_name=slug,
            family="openai_compat",
            base_url="https://example.invalid",
            fetch_models=True,
        )
        return get_provider(slug)

    def test_mounted_row_spec_is_used(self, monkeypatch):
        provider = self._provider("demo-mounted")
        seen: list[str] = []

        def custom_fetch(prov):
            seen.append(prov.slug)
            return [FetchedModel(id="m1", name="M One")]

        host = PluginHost(BASE)
        ctx = host.mount()
        try:
            ctx.models.register(ModelFetchSpec(slug="demo-mounted", fetch=custom_fetch))
            # The fetcher reaches the mounted registry through the active
            # context, which only ``boot`` publishes.
            monkeypatch.setattr("ctx.plugins.bootstrap.active_context", lambda: ctx)
            monkeypatch.setattr(model_fetcher, "_write_cache", lambda *a, **k: None)
            models = model_fetcher._fetch_models_sync(provider)
        finally:
            host.dispose()
        assert seen == ["demo-mounted"]
        assert [m.id for m in models] == ["m1"]

    def test_mounted_override_wins_over_the_builtin_spec(self, monkeypatch):
        provider = get_provider("codex")
        override = ModelFetchSpec(slug="codex")
        host = PluginHost(BASE)
        ctx = host.mount()
        try:
            monkeypatch.setattr("ctx.plugins.bootstrap.active_context", lambda: ctx)
            assert model_fetcher._spec_for(provider) is not override
            ctx.models.register(override)
            assert model_fetcher._spec_for(provider) is override
            ctx.models.unregister("codex")
            assert model_fetcher._spec_for(provider) is not None
        finally:
            host.dispose()

    def test_rows_without_a_spec_use_the_shared_pipeline(self, monkeypatch):
        provider = self._provider("demo-generic")
        host = PluginHost(BASE)
        host.mount()
        try:
            assert model_fetcher._spec_for(provider) is None
            monkeypatch.setattr(
                "ctx.ai.oauth._fetch._request_json",
                lambda url, headers: {"data": [{"id": "x1", "name": "X One"}]},
            )
            monkeypatch.setattr(model_fetcher, "_write_cache", lambda *a, **k: None)
            models = model_fetcher._fetch_models_sync(provider)
        finally:
            host.dispose()
        assert [m.id for m in models] == ["x1"]

    def test_fallback_without_a_host(self, monkeypatch):
        provider = get_provider("codex")
        monkeypatch.setattr("ctx.plugins.bootstrap.active_context", lambda: None)
        spec = model_fetcher._spec_for(provider)
        assert spec is not None
        assert spec.slug == "codex"

    def test_spec_normalizer_runs_before_parse(self, monkeypatch):
        provider = self._provider("demo-normalized")
        monkeypatch.setattr(
            "ctx.ai.oauth._fetch._request_json",
            lambda url, headers: {"models": [{"weird_id": "a/b", "label": "AB"}]},
        )
        monkeypatch.setattr(model_fetcher, "_write_cache", lambda *a, **k: None)

        def normalize(raw):
            return [
                {"id": r["weird_id"], "name": r["label"], "context_length": 32000} for r in raw
            ]

        monkeypatch.setattr(
            model_fetcher, "_spec_for", lambda p: ModelFetchSpec(slug=p.slug, normalizer=normalize)
        )
        models = model_fetcher._fetch_models_sync(provider)
        assert [(m.id, m.name, m.context_length) for m in models] == [("a/b", "AB", 32000)]


def test_model_fetch_service_is_reachable_via_context_property():
    host = PluginHost(BASE)
    ctx = host.mount()
    try:
        assert isinstance(ctx.models, ModelFetchService)
    finally:
        host.dispose()
