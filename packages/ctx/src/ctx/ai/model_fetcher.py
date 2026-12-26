"""Auto-fetch model lists from provider /models endpoints.

When a provider has ``fetch_models: true`` in provider.yaml, this module
fetches ``<base_url>/models`` (or whatever a provider-specific fetcher does),
parses the response, and caches it under ``~/.ctx/models/<provider>.json``.

This module is a thin dispatcher: the provider-specific auth, request shape
and parsing live in ``ctx.ai.oauth.<provider>:MODEL_FETCH_SPEC``, where the
spec is built through ``_fetch.model()`` and registers itself. What stays here
is what is genuinely shared — the cache read/write, the parse step, the model lookups the
catalog uses, and the limit enrichment.

Fetching is opt-in: call ``refresh_provider_models(slug)`` or
``refresh_all_provider_models()`` to trigger a fetch. The catalog
only reads from cache, never blocks on network I/O.
"""

from __future__ import annotations

import logging
import os
from contextlib import suppress
from typing import Any

from ctx.ai.model_cache import (
    _IDS_CACHE,
    _LITE_CACHE,
    _MODELS_CACHE,
    CACHE_DIR,
    DEFAULT_COOLDOWN,
    FetchedModel,
    _cache_path,
    _get_cache_dir,
    _read_cache,
    _write_cache,
)
from ctx.ai.models import ApiType, Model, invalidate_all_models_cache

# Re-exported for backwards compatibility: these moved to ctx.ai.model_cache
# so the plugin layer can import the type without importing this dispatcher.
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
    "fetched_ids",
    "get_fetched_models",
    "refresh_all_provider_models",
    "refresh_provider_models",
]

logger = logging.getLogger(__name__)


def _spec_for(provider: Any) -> Any | None:
    """The ``ModelFetchSpec`` for ``provider``: a mounted override, else its own.

    A composition can register its own spec on ``ctx.models``, which wins for
    that composition. Otherwise the provider's oauth module owns it through
    ``_fetch.model()``, and :func:`builtin_spec` imports that module on demand.
    """
    try:
        from ctx.plugins.bootstrap import active_context

        ctx = active_context()
        if ctx is not None and "models" in ctx:
            mounted = ctx.models.get(provider.slug)
            if mounted is not None:
                return mounted
    except Exception:  # noqa: BLE001
        logger.debug("model fetch registry lookup failed", exc_info=True)
    from ctx.ai.oauth._fetch import builtin_spec

    return builtin_spec(provider.slug)


def _resolve_api_key(provider) -> str | None:
    if provider.api_key_env:
        key = os.environ.get(provider.api_key_env)
        if key:
            return key
    # check stored dynamic / oauth keys (cline, etc.)
    try:
        from ctx.ai.oauth.dynamic import get_dynamic_api_key

        dyn = get_dynamic_api_key(provider.slug)
        if dyn:
            return dyn
    except Exception:  # noqa: BLE001
        logger.debug("dynamic api key lookup failed", exc_info=True)
    if provider.api_key_optional:
        return "ctx-local"
    return None


def _reported_free(raw: dict[str, Any]) -> bool | None:
    """A provider's own free/metered flag, or ``None`` when it states neither.

    FreePi publishes ``access: "free_unlimited" | "free" | "premium_only"``
    next to a plain ``free`` boolean; the other catalogs leave both out.
    """
    access = raw.get("access")
    if isinstance(access, str):
        if access in ("free", "free_unlimited"):
            return True
        if access == "premium_only":
            return False
    free = raw.get("free")
    return free if isinstance(free, bool) else None


def _is_free_model(raw: dict[str, Any]) -> bool:
    bp = raw.get("benchmark_pricing")
    if not isinstance(bp, dict):
        return False
    return bp.get("input_per_mtok_min", 1) == 0 and bp.get("output_per_mtok_min", 1) == 0


def _parse_models(
    raw_models: list[dict[str, Any]], parser_config, provider_slug: str | None = None
) -> list[FetchedModel]:
    models: list[FetchedModel] = []
    flatten_field = getattr(parser_config, "flatten_field", None)
    for raw in raw_models:
        if flatten_field and isinstance(raw, dict):
            raw = raw.get(flatten_field, raw)

        model_id = raw.get(parser_config.id_field, "")
        if not model_id:
            continue

        api_model_id = ""
        if _is_free_model(raw):
            api_model_id = model_id
            model_id = f"{model_id}-free"

        name = raw.get(parser_config.name_field, model_id)
        # FreePi repeats its marketing line in "name" ("Particle-1 · 🔥 Free
        # Unlimited: limited time") and keeps the plain label in display_name.
        display = raw.get("display_name")
        if isinstance(display, str) and display.strip():
            name = display.strip()
        elif isinstance(name, str) and name.startswith(f"{model_id}:"):
            # Some providers prefix the name with the model id; strip it.
            candidate = name.split(":", 1)[1].strip()
            if candidate:
                name = candidate

        context_length = 0
        ctx_val = raw.get(parser_config.context_field)
        if ctx_val is not None:
            with suppress(TypeError, ValueError):
                context_length = int(ctx_val)

        max_output = 0
        out_val = raw.get(parser_config.output_field)
        if out_val is not None:
            with suppress(TypeError, ValueError):
                max_output = int(out_val)

        supports_images = False
        arch = raw.get("architecture")
        if isinstance(arch, dict):
            modalities = arch.get("input_modalities", [])
            supports_images = "image" in modalities if isinstance(modalities, list) else False
        if not supports_images:
            modalities = raw.get("input_modalities")
            supports_images = isinstance(modalities, list) and "image" in modalities

        supports_thinking = False
        thinking_level_map = None

        if raw.get("supports_reasoning") or raw.get("reasoning"):
            supports_thinking = True
        supported_params = raw.get("supported_parameters") or []
        if isinstance(supported_params, list) and (
            "reasoning" in supported_params or "reasoning_effort" in supported_params
        ):
            supports_thinking = True

        raw_ro = raw.get("reasoning_options") or (
            raw.get("opencode", {}).get("reasoning_options")
            if isinstance(raw.get("opencode"), dict)
            else None
        )
        if raw_ro:
            from ctx.ai.thinking import parse_models_dev_reasoning_options

            thinking_level_map = parse_models_dev_reasoning_options(
                raw_ro, max_tokens=max_output or None
            )
            if thinking_level_map:
                supports_thinking = True

        from ctx.ai.context_length import context_length_manager

        limits = context_length_manager.get_limits(model_id, provider=provider_slug)
        if not supports_thinking and limits.supports_reasoning:
            supports_thinking = True
        if thinking_level_map is None and limits.thinking_level_map:
            thinking_level_map = limits.thinking_level_map
            supports_thinking = True
        if context_length == 0 and limits.context > 0:
            context_length = limits.context
        if max_output == 0 and limits.output > 0:
            max_output = limits.output

        raw_api = raw.get("api")
        # A provider that reports its own free/metered flag wins (DeepAI marks
        # zero-Theos models in the normalized catalog); benchmark pricing is
        # only a fallback for the providers that publish it.
        reported_free = raw.get("is_free")
        if not isinstance(reported_free, bool):
            # FreePi marks the ad-funded lane as access/free rather than is_free.
            reported_free = _reported_free(raw)
        is_free = reported_free if isinstance(reported_free, bool) else _is_free_model(raw)
        models.append(
            FetchedModel(
                id=model_id,
                name=name,
                context_length=context_length,
                max_output_tokens=max_output,
                supports_images=supports_images,
                api_model_id=api_model_id,
                supports_thinking=supports_thinking,
                thinking_level_map=thinking_level_map,
                is_free=is_free,
                api=str(raw_api).strip().lower() if isinstance(raw_api, str) and raw_api else "",
            )
        )

    return models


def _fetch_models_sync(provider) -> list[FetchedModel]:
    """Fetch models through the provider's spec (sync, with network).

    The spec owns the request shape: either a generic ``/models`` GET with the
    provider's auth headers plus optional normalizer, or a custom fetcher that
    returns :class:`FetchedModel` objects directly (devin, codex).
    """
    if not provider.fetch_models:
        return []
    spec = _spec_for(provider)
    if spec is None:
        if not provider.base_url:
            return []
        from ctx.ai.oauth._fetch import ModelFetchSpec

        spec = ModelFetchSpec(slug=provider.slug)
    from ctx.ai.oauth._fetch import fetch_models

    return fetch_models(spec, provider)


def refresh_provider_models(slug: str) -> int:
    """Force-refresh a single provider's model cache. Returns model count."""
    from ctx.ai.provider_catalog import get

    invalidate_all_models_cache()

    provider = get(slug)
    if provider is None or not provider.fetch_models:
        return 0
    models = _fetch_models_sync(provider)
    return len(models)


def refresh_all_provider_models(provider_slugs: list[str] | None = None) -> dict[str, int]:
    """Force-refresh providers. Returns {slug: model_count}.

    When ``provider_slugs`` is provided, only those providers are refreshed.
    This allows callers to skip providers already covered by the dynamic
    fetcher and avoid duplicate sequential network I/O.
    """
    from ctx.ai.provider_catalog import list_providers

    invalidate_all_models_cache()
    allowed = set(provider_slugs) if provider_slugs is not None else None
    results: dict[str, int] = {}
    for p in list_providers():
        if not p.fetch_models:
            continue
        if allowed is not None and p.slug not in allowed:
            continue
        models = _fetch_models_sync(p)
        results[p.slug] = len(models)
    return results


def fetched_ids(provider) -> set[str]:
    """Ids this provider has cached, without resolving any token limits.

    ``get_fetched_models`` enriches each entry (limits lookup, vision flags),
    which costs about a second across the whole catalog. A caller that only
    wants to know *whether* an id exists can read the ids instead.
    """
    ids = _IDS_CACHE.get(provider.slug)
    if ids is None:
        ids = {entry.id for entry in (_read_cache(provider.slug) or [])}
        _IDS_CACHE[provider.slug] = ids
    return ids


def get_fetched_models(provider, *, enrich: bool = True) -> list[Model]:
    """Get fetched models from cache only (no network). Returns empty if not cached.

    Materialising a provider's list resolves token limits for every entry,
    which is the single most expensive catalog step, and lookups walk every
    provider (``find_model`` with no provider scope). The result is memoized per
    provider and invalidated when a refresh rewrites the cache.

    ``enrich=False`` skips the limits lookup and reports only what the cache
    itself recorded, which is what a menu needs to list names; the selected
    model is enriched the moment it is chosen.
    """
    memo = _MODELS_CACHE if enrich else _LITE_CACHE
    memoized = memo.get(provider.slug)
    if memoized is not None:
        return list(memoized)
    models = _build_fetched_models(provider, enrich=enrich)
    memo[provider.slug] = models
    return list(models)


def _entry_sees_images(provider, entry) -> bool:
    """Whether this fetched entry accepts image input.

    The provider's own listing is per-model evidence and wins. A provider-wide
    ``supports_vision`` flag must not: ``devin`` sets it while still listing
    text-only models, so trusting it marks those models as vision.
    """
    if entry.supports_images:
        return True
    return bool(provider.vision_models) and provider.sees_images(entry.id)


def _build_fetched_models(provider, *, enrich: bool = True) -> list[Model]:
    cached = _read_cache(provider.slug)
    if not cached:
        return []

    from ctx.ai.provider_catalog import provider_api_type

    context_length_manager = None
    if enrich:
        from ctx.ai.context_length import context_length_manager as manager

        context_length_manager = manager

    # cline free list for is_free marking
    cline_free_ids: set[str] = set()
    if provider.slug == "cline":
        try:
            from ctx.ai.oauth.cline import get_cline_free_model_ids

            cline_free_ids = get_cline_free_model_ids(allow_fetch=False)
        except Exception:  # noqa: BLE001
            cline_free_ids = set()

    models: list[Model] = []
    for entry in cached:
        if context_length_manager is None:
            # Names only: the cache already carries the id, flags and (for most
            # providers) a context length, so no limits lookup is needed here.
            lite_api = provider_api_type(provider)
            if entry.api:
                with suppress(ValueError):
                    lite_api = ApiType(entry.api)
            models.append(
                Model(
                    id=entry.id,
                    provider=provider.slug,
                    api=lite_api,
                    base_url=entry.base_url or provider.base_url or "",
                    max_tokens=entry.max_output_tokens or provider.max_tokens,
                    supports_images=_entry_sees_images(provider, entry),
                    supports_thinking=entry.supports_thinking or provider.supports_thinking,
                    thinking_level_map=entry.thinking_level_map,
                    context_window=entry.context_length or None,
                    supports_tools=provider.supports_tools,
                    supports_audio=False,
                    api_model_id=entry.api_model_id,
                    is_free=entry.is_free,
                    hidden=entry.hidden,
                )
            )
            continue

        limits = context_length_manager.get_limits(entry.id, provider=provider.slug)
        is_matched = (
            limits.context > 0
            or limits.supports_reasoning
            or limits.thinking_level_map is not None
            or entry.id in context_length_manager._limits
        )

        max_tokens = entry.max_output_tokens or provider.max_tokens
        supports_images = _entry_sees_images(provider, entry)
        supports_thinking = entry.supports_thinking or provider.supports_thinking
        context_window = entry.context_length or None

        if is_matched:
            if context_window is None or context_window == 0:
                context_window = limits.context
            if max_tokens == 0 or max_tokens == provider.max_tokens:
                max_tokens = limits.output
            if not supports_thinking:
                supports_thinking = limits.supports_reasoning
            if not supports_images and not provider.vision_models:
                supports_images = limits.supports_vision
            supports_tools = limits.supports_tools
            supports_audio = limits.supports_audio
            thinking_level_map = entry.thinking_level_map or limits.thinking_level_map
        else:
            supports_tools = provider.supports_tools
            supports_audio = False
            thinking_level_map = entry.thinking_level_map

        if thinking_level_map and not supports_thinking:
            supports_thinking = True

        is_free = entry.is_free
        if provider.slug == "cline" and not is_free:
            is_free = entry.id in cline_free_ids
        api = provider_api_type(provider)
        if entry.api:
            with suppress(ValueError):
                api = ApiType(entry.api)
        models.append(
            Model(
                id=entry.id,
                provider=provider.slug,
                api=api,
                base_url=entry.base_url or provider.base_url or "",
                max_tokens=max_tokens,
                supports_images=supports_images,
                supports_thinking=supports_thinking,
                thinking_level_map=thinking_level_map,
                context_window=context_window,
                supports_tools=supports_tools,
                supports_audio=supports_audio,
                api_model_id=entry.api_model_id,
                is_free=is_free,
                hidden=entry.hidden,
            )
        )
    return models
