"""Disk cache for fetched provider catalogs."""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
from typing import Any

from .entries import CachedCatalog
from .providers import CACHE_DIR_NAME, logger


def get_cache_dir() -> Path:
    """Return the directory where per-provider model catalogs are cached."""
    from ctx.core.paths import get_config_dir

    base = os.environ.get("CTX_MODELS_CACHE_DIR")
    if base:
        return Path(base)
    return get_config_dir() / CACHE_DIR_NAME


def _cache_path(provider: str) -> Path:
    safe = provider.replace("/", "_").replace("..", "_")
    return get_cache_dir() / f"{safe}.json"


def _cache_name(provider: str) -> str:
    return f"dynamic:{provider}"


#: Parsed catalogs memoized per provider. Model lookups on the input path run
#: many times per turn, and each uncached read decodes the full provider
#: payload from sqlite — for every provider when the active model is not in
#: the static catalog. Keyed on the store reader so a changed store (tests,
#: reloads) never serves a stale parse.
_parsed_caches: dict[tuple[str, int], CachedCatalog | None] = {}


def clear_catalog_cache() -> None:
    """Drop memoized parsed catalogs (tests, or after an out-of-band write)."""
    _parsed_caches.clear()


def _read_cache(provider: str) -> CachedCatalog | None:
    from ctx.core import store

    memo_key = (provider, id(store.get_catalog))
    if memo_key in _parsed_caches:
        return _parsed_caches[memo_key]

    data: dict[str, Any] | None = None
    store_failed = False
    try:
        data = store.get_catalog(_cache_name(provider))
    except Exception as exc:  # noqa: BLE001
        store_failed = True
        logger.debug("Failed to read catalog for %s: %s", provider, exc)
    if data is None:
        # One-time migration from the per-provider JSON files this used to
        # write; the row is the store now and the file is only a fallback.
        data = _read_legacy_cache(provider)
        if data is None:
            if not store_failed:
                _parsed_caches[memo_key] = None
            return None
        with contextlib.suppress(Exception):
            store.put_catalog(_cache_name(provider), data)
    try:
        catalog = CachedCatalog.from_dict(data)
    except (TypeError, ValueError) as exc:
        logger.debug("Discarding corrupt catalog for %s: %s", provider, exc)
        _parsed_caches[memo_key] = None
        return None
    _parsed_caches[memo_key] = catalog
    return catalog


def _read_legacy_cache(provider: str) -> dict[str, Any] | None:
    path = _cache_path(provider)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _write_cache(catalog: CachedCatalog) -> None:
    from ctx.core import store

    for key in [k for k in _parsed_caches if k[0] == catalog.provider]:
        del _parsed_caches[key]
    try:
        store.put_catalog(_cache_name(catalog.provider), catalog.to_dict())
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to write catalog for %s: %s", catalog.provider, exc)
    # The legacy fetcher memoizes per-provider lists (empty ones included);
    # drop its memos or pickers keep serving the pre-refresh list all session.
    with contextlib.suppress(Exception):
        from ctx.ai import model_fetcher as _fetcher

        for memo in (_fetcher._MODELS_CACHE, _fetcher._LITE_CACHE, _fetcher._IDS_CACHE):
            memo.pop(catalog.provider, None)
    # Same for the whole-catalog memo in ctx.ai.models: a TTL fetch that
    # lands here (not via an explicit refresh) must not leave it stale.
    with contextlib.suppress(Exception):
        from ctx.ai.models import invalidate_all_models_cache

        invalidate_all_models_cache()
