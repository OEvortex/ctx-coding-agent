"""Dynamic model lookups must not re-read and re-parse sqlite catalogs.

Pressing Enter with an active model that is not in the static catalog stalled
the TUI event loop for ~150 ms per ``prepare_for_run`` because every
``find_dynamic_model`` call decoded each provider's cached catalog again.
Parsed catalogs are now memoized per provider and invalidated on refresh.
"""

from __future__ import annotations

import time

import pytest
from ctx.ai import dynamic_models
from ctx.ai.dynamic_models import cache as catalog_cache
from ctx.core import store


@pytest.fixture
def fake_store(monkeypatch):
    rows: dict[str, dict] = {}
    calls: list[str] = []

    def get_catalog(name, conn=None):
        calls.append(name)
        return rows.get(name)

    def put_catalog(name, payload, fetched_at=None, conn=None):
        rows[name] = payload

    monkeypatch.setattr(store, "get_catalog", get_catalog)
    monkeypatch.setattr(store, "put_catalog", put_catalog)
    catalog_cache.clear_catalog_cache()
    yield rows, calls
    catalog_cache.clear_catalog_cache()


def _write(provider: str, *model_ids: str) -> None:
    dynamic_models._write_cache(
        dynamic_models.CachedCatalog(
            provider=provider,
            fetched_at=time.time(),
            models=[
                dynamic_models.DynamicModelEntry(
                    id=model_id, name=model_id, context_window=128_000
                )
                for model_id in model_ids
            ],
        )
    )


class TestCatalogMemo:
    def test_repeated_lookup_reads_store_once(self, fake_store):
        _, calls = fake_store
        _write("kilo", "kilo-model")
        calls.clear()

        assert dynamic_models.find_dynamic_model("kilo-model", "kilo") is not None
        assert calls == ["dynamic:kilo"]

        for _ in range(5):
            assert dynamic_models.find_dynamic_model("kilo-model", "kilo") is not None
        assert calls == ["dynamic:kilo"]

    def test_missing_lookup_is_memoized(self, fake_store):
        _, calls = fake_store
        _write("kilo", "kilo-model")
        calls.clear()

        assert dynamic_models.find_dynamic_model("absent", "kilo") is None
        assert dynamic_models.find_dynamic_model("absent", "kilo") is None
        assert calls == ["dynamic:kilo"]

    def test_write_invalidates_parsed_catalog(self, fake_store):
        _write("kilo", "kilo-model")
        assert dynamic_models.find_dynamic_model("kilo-model", "kilo") is not None

        _write("kilo", "replacement-model")
        assert dynamic_models.find_dynamic_model("kilo-model", "kilo") is None
        assert dynamic_models.find_dynamic_model("replacement-model", "kilo") is not None

    def test_provider_models_reuses_memo(self, fake_store):
        _, calls = fake_store
        _write("kilo", "kilo-model")
        calls.clear()

        first = dynamic_models.get_provider_models("kilo")
        second = dynamic_models.get_provider_models("kilo")
        assert [m.id for m in first] == ["kilo-model"]
        assert [m.id for m in second] == ["kilo-model"]
        assert calls == ["dynamic:kilo"]

    def test_clear_catalog_cache_forces_reread(self, fake_store):
        _, calls = fake_store
        _write("kilo", "kilo-model")
        calls.clear()

        dynamic_models.find_dynamic_model("kilo-model", "kilo")
        catalog_cache.clear_catalog_cache()
        dynamic_models.find_dynamic_model("kilo-model", "kilo")
        assert calls == ["dynamic:kilo", "dynamic:kilo"]
