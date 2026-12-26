"""On-disk cache of a provider's fetched model list.

This is the storage half of the model-fetch seam: the fetch plugins in
``ctx.ai.oauth.<provider>`` produce :class:`FetchedModel` entries, and
:mod:`ctx.ai.model_fetcher` reads them back for the catalog. Keeping the
dataclass and the store calls here (rather than in ``model_fetcher``) lets the
plugin layer import the type without importing the fetcher module, which would
be a cycle: the fetcher dispatches through the plugin registry.

The in-process memos live here too, because every writer (the legacy fetcher and
the dynamic catalog) invalidates the same set.
"""

from __future__ import annotations

import json
import logging
import os
import time
from contextlib import suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ctx.ai.models import invalidate_all_models_cache

logger = logging.getLogger(__name__)


CACHE_DIR = "models"
DEFAULT_COOLDOWN = 60  # minutes

#: provider slug -> models built from its cached fetch, in this process.
_MODELS_CACHE: dict[str, list[Any]] = {}

#: Same, but without resolving token limits (names/metadata only).
_LITE_CACHE: dict[str, list[Any]] = {}

#: provider slug -> model ids present in its cached fetch, in this process.
_IDS_CACHE: dict[str, set[str]] = {}


@dataclass
class FetchedModel:
    id: str
    name: str
    context_length: int = 0
    max_output_tokens: int = 0
    supports_images: bool = False
    api_model_id: str = ""
    supports_thinking: bool = False
    thinking_level_map: dict[str, str | None] | None = None
    is_free: bool = False
    hidden: bool = False
    # Per-model endpoint override (a provider's multi-route gateway). Empty =
    # use the provider-level base_url.
    base_url: str = ""
    # Per-model transport override (e.g. "openai-responses"). Empty = use the
    # provider's api type.
    api: str = ""


def _get_cache_dir() -> Path:
    from ctx.core.paths import get_config_dir

    env = os.environ.get("CTX_MODELS_CACHE_DIR")
    return Path(env) if env else get_config_dir() / CACHE_DIR


def _cache_path(provider_slug: str) -> Path:
    return _get_cache_dir() / f"{provider_slug}.json"


def _cached_entry_api(entry: dict[str, Any]) -> str:
    """Per-model transport override from a cached entry.

    Caches written before per-model overrides existed have no top-level
    ``api``; the provider's raw catalog entry still carries it, so fall back to
    that instead of silently sending such a model down the default transport.
    """
    value = entry.get("api")
    if not value:
        raw = entry.get("raw")
        if isinstance(raw, dict):
            value = raw.get("api") or raw.get("endpoint_type")
    return str(value).strip().lower() if isinstance(value, str) else ""


def _read_cache(provider_slug: str, *, check_cooldown: bool = False) -> list[FetchedModel] | None:
    from ctx.core import store

    data: dict | None = None
    try:
        data = store.get_catalog(f"fetch:{provider_slug}")
    except Exception:  # noqa: BLE001
        data = None
    from_fallback = False
    if data is None:
        # Refreshes land in the dynamic: row first (the dynamic fetcher speaks
        # gateways the legacy one cannot, e.g. kilo's banner headers). Its
        # entries parse through the same shape below, so fall back to it
        # before the legacy JSON files.
        try:
            data = store.get_catalog(f"dynamic:{provider_slug}")
        except Exception:  # noqa: BLE001
            data = None
        from_fallback = data is not None
    if data is None:
        # One-time migration from the per-provider JSON files this used to
        # write; the row is the store now and the file is only a fallback.
        try:
            data = json.loads(_cache_path(provider_slug).read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return None
        from_fallback = True
    if from_fallback:
        with suppress(Exception):
            store.put_catalog(f"fetch:{provider_slug}", data)

    if check_cooldown:
        fetched_at = data.get("fetched_at", 0)
        cooldown = data.get("cooldown_minutes", DEFAULT_COOLDOWN) * 60
        if time.time() - fetched_at > cooldown:
            return None

    models = []
    for entry in data.get("models", []):
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        ctx = entry.get("context_length")
        if ctx is None:
            ctx = entry.get("context_window", 0)
        max_out = entry.get("max_output_tokens")
        if max_out is None:
            max_out = entry.get("max_tokens", 0)

        models.append(
            FetchedModel(
                id=str(entry["id"]),
                name=str(entry.get("name", entry["id"])),
                context_length=int(ctx) if ctx else 0,
                max_output_tokens=int(max_out) if max_out else 0,
                supports_images=bool(entry.get("supports_images", False)),
                api_model_id=str(entry.get("api_model_id", "")),
                supports_thinking=bool(entry.get("supports_thinking", False)),
                thinking_level_map=entry.get("thinking_level_map"),
                is_free=bool(entry.get("is_free", False)),
                hidden=bool(entry.get("hidden", False)),
                base_url=str(entry.get("base_url", "")),
                api=_cached_entry_api(entry),
            )
        )
    return models


def _write_cache(provider_slug: str, models: list[FetchedModel], cooldown_minutes: int) -> None:
    from ctx.core import store

    _MODELS_CACHE.pop(provider_slug, None)
    _LITE_CACHE.pop(provider_slug, None)
    _IDS_CACHE.pop(provider_slug, None)
    # A fetch landing here (devin/sync paths) must not leave the
    # whole-catalog memo in ctx.ai.models serving the pre-fetch list.
    invalidate_all_models_cache()
    try:
        store.put_catalog(
            f"fetch:{provider_slug}",
            {
                "fetched_at": time.time(),
                "cooldown_minutes": cooldown_minutes,
                "models": [asdict(m) for m in models],
            },
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to write model cache for %s: %s", provider_slug, exc)


__all__ = [
    "CACHE_DIR",
    "DEFAULT_COOLDOWN",
    "_IDS_CACHE",
    "_LITE_CACHE",
    "_MODELS_CACHE",
    "FetchedModel",
    "_cache_path",
    "_get_cache_dir",
    "_read_cache",
    "_write_cache",
]
