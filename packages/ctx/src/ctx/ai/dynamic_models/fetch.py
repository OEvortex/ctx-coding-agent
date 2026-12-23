"""Fetching, parsing and refreshing provider catalogs."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import aiohttp

from ctx.ai.context_length import safe_max_output_tokens
from ctx.ai.models import ApiType, Model
from ctx.ai.thinking import parse_models_dev_reasoning_options

from .cache import _read_cache, _write_cache, get_cache_dir
from .entries import CachedCatalog, DynamicModelEntry
from .models_dev import (
    _entry_api,
    _entry_id,
    _entry_name,
    _fetch_models_dev,
    _find_spec_in_models_dev,
    _flatten_entry,
    _is_free_model,
    _normalize_deepai_models,
    _parse_pricing,
    _raw_model_list,
    _read_models_dev_sync,
    _supports_images,
)
from .providers import (
    CACHE_DIR_NAME,
    CACHE_TTL_SECONDS,
    DYNAMIC_PROVIDERS,
    FETCH_TIMEOUT_SECONDS,
    HTTP_CONNECTOR_LIMIT,
    HTTP_CONNECTOR_LIMIT_PER_HOST,
    MAX_CONCURRENT_FETCHES,
    DynamicProviderConfig,
    _ensure_dynamic_providers,
    _get_cline_free_ids,
    get_dynamic_provider,
    logger,
    register_dynamic_provider,
)

_FETCH_TIMEOUT = aiohttp.ClientTimeout(total=FETCH_TIMEOUT_SECONDS, connect=3.0)


def _new_client_session() -> aiohttp.ClientSession:
    """Create an aiohttp session with the shared timeout and connection limits."""
    return aiohttp.ClientSession(
        timeout=_FETCH_TIMEOUT,
        connector=aiohttp.TCPConnector(
            limit=HTTP_CONNECTOR_LIMIT, limit_per_host=HTTP_CONNECTOR_LIMIT_PER_HOST
        ),
    )


# In-memory cache for models.dev to avoid re-reading/parsing per provider.
_models_dev_mem: dict[str, Any] | None = None
_models_dev_mem_at: float = 0.0


def _parse_models(
    raw_models: list[dict[str, Any]],
    models_dev: dict[str, Any] | None = None,
    provider: str | None = None,
) -> list[DynamicModelEntry]:
    explicit_models_dev = models_dev is not None
    if models_dev is None:
        models_dev = _read_models_dev_sync()

    entries: list[DynamicModelEntry] = []
    for raw_entry in raw_models:
        raw = _flatten_entry(raw_entry)
        model_id = _entry_id(raw)
        if not model_id:
            continue
        # Codex flags catalog entries that cannot be used via the API.
        if raw.get("supported_in_api") is False:
            continue
        # Skip embedding / image-only models
        output_modalities = raw.get("output_modalities")
        if isinstance(output_modalities, list) and "image" in output_modalities:
            continue
        arch = raw.get("architecture")
        if isinstance(arch, dict):
            modalities = arch.get("output_modalities")
            if isinstance(modalities, list) and "image" in modalities and "text" not in modalities:
                continue

        prompt_cost, completion_cost, pricing_known = _parse_pricing(raw)
        name = _entry_name(raw, model_id)

        spec = _find_spec_in_models_dev(model_id, models_dev, provider=provider)

        # Provider-reported fields win; the models.dev spec is only a fallback
        # for providers that don't publish a given limit themselves.

        # 1. Context window
        raw_ctx = raw.get("context_length")
        context_window = int(raw_ctx) if raw_ctx else None
        if context_window is None and spec:
            spec_ctx = spec.get("limit", {}).get("context")
            context_window = int(spec_ctx) if spec_ctx else None

        # 2. Max output tokens
        raw_max = (
            raw.get("max_completion_tokens")
            or (raw.get("top_provider") or {}).get("max_completion_tokens")
            or raw.get("max_tokens")
        )
        max_tokens = int(raw_max) if raw_max else None
        if max_tokens is None and spec:
            spec_out = spec.get("limit", {}).get("output")
            max_tokens = int(spec_out) if spec_out else None

        if context_window and max_tokens and context_window - max_tokens <= 8192:
            max_tokens = safe_max_output_tokens(context_window)

        # 3. Supports thinking/reasoning — explicit provider signals win,
        # then the models.dev spec, then name heuristics.
        supports_params = raw.get("supported_parameters") or []
        supports_thinking = None
        for key in ("supports_reasoning", "reasoning"):
            if key in raw:
                supports_thinking = bool(raw[key])
                break
        if supports_thinking is None and (
            "reasoning" in supports_params or "reasoning_effort" in supports_params
        ):
            supports_thinking = True
        raw_ro_early = raw.get("reasoning_options") or (
            raw.get("opencode", {}).get("reasoning_options")
            if isinstance(raw.get("opencode"), dict)
            else None
        )
        if supports_thinking is None and raw_ro_early:
            supports_thinking = True
        if supports_thinking is None and spec and "reasoning" in spec:
            supports_thinking = bool(spec.get("reasoning"))
        if supports_thinking is None:
            model_id_lower = model_id.lower()
            supports_thinking = bool("thinking" in model_id_lower or "reasoning" in model_id_lower)

        # 3b. Reasoning-effort detection — provider's own options win.
        thinking_level_map = None
        if raw_ro_early:
            thinking_level_map = parse_models_dev_reasoning_options(
                raw_ro_early, max_tokens=max_tokens
            )
        if thinking_level_map is None and spec:
            thinking_level_map = parse_models_dev_reasoning_options(
                spec.get("reasoning_options"), max_tokens=max_tokens
            )
        if thinking_level_map is None and not explicit_models_dev:
            from ctx.ai.context_length import context_length_manager

            lims = context_length_manager.get_limits(model_id, provider=provider)
            if lims.thinking_level_map:
                thinking_level_map = lims.thinking_level_map
                if not supports_thinking:
                    supports_thinking = True
        if thinking_level_map and not supports_thinking:
            supports_thinking = True

        # 4. Supports images — provider's own modality list wins.
        supports_images = None
        arch_modalities = None
        if isinstance(arch, dict):
            arch_modalities = arch.get("input_modalities")
        raw_modalities = (
            arch_modalities if arch_modalities is not None else raw.get("input_modalities")
        )
        if isinstance(raw_modalities, list):
            supports_images = "image" in raw_modalities
        if supports_images is None and spec:
            input_modalities = spec.get("modalities", {}).get("input", [])
            if input_modalities:
                supports_images = "image" in input_modalities
        if supports_images is None:
            supports_images = _supports_images(raw)

        # A provider-reported is_free wins in both directions (DeepAI marks
        # zero-Theos models free and metered ones not); otherwise fall back to
        # the pricing/name heuristic.
        reported_free = raw.get("is_free")
        if not isinstance(reported_free, bool):
            # FreePi marks the ad-funded lane as access/free rather than is_free.
            from ctx.ai import model_fetcher as _fetcher

            reported_free = _fetcher._reported_free(raw)
        if isinstance(reported_free, bool):
            is_free = reported_free
        else:
            is_free = _is_free_model(name, prompt_cost, completion_cost, pricing_known)

        entry = DynamicModelEntry(
            id=model_id,
            name=name,
            context_window=context_window,
            max_tokens=max_tokens,
            supports_images=supports_images,
            supports_thinking=supports_thinking,
            thinking_level_map=thinking_level_map,
            is_free=is_free,
            pricing_known=pricing_known,
            hidden=raw.get("visibility") == "hide",
            api=_entry_api(raw),
            raw=raw,
        )
        entries.append(entry)
    return entries


async def _async_fetch_catalog(
    config: DynamicProviderConfig,
    *,
    api_key: str | None,
    force: bool = False,
    client: aiohttp.ClientSession | None = None,
    models_dev: dict[str, Any] | None = None,
) -> CachedCatalog:
    """Fetch the live model list for a single provider, refreshing the cache.

    Prefer passing a shared ``client`` and ``models_dev`` when fetching in batch.
    """
    if not force:
        cached = _read_cache(config.name)
        if cached and (time.time() - cached.fetched_at) < CACHE_TTL_SECONDS:
            return cached

    if not api_key and not config.api_key_optional and not config.openmodelendpoint:
        cached = _read_cache(config.name)
        if cached:
            return cached
        raise RuntimeError(
            f"No API key found for {config.name}. "
            f"Set {config.env_var} or /login for this provider."
        )

    headers = {"Accept": "application/json", **config.headers}
    if api_key:
        # DeepAI uses "Api-Key" instead of "Authorization: Bearer" and requires
        # custom X-DeepAI-Code-* headers — build them here to keep the credential
        # module as the single source of truth for the lane protocol.
        if config.name == "deepai":
            try:
                from ctx.ai.oauth.deepai import DeepAICredentials, build_headers, get_machine_id

                creds = DeepAICredentials(api_key=api_key, machine_id=get_machine_id())
                headers = build_headers(creds)
            except Exception:  # noqa: BLE001
                # Fallback: use Api-Key header at minimum
                headers["Api-Key"] = api_key
        else:
            headers["Authorization"] = f"Bearer {api_key}"

    base = config.base_url.rstrip("/")
    endpoint = config.models_endpoint or "/models"
    # ensure leading slash
    if not endpoint.startswith("/"):
        endpoint = "/" + endpoint
    url = f"{base}{endpoint}"

    async def _fetch(
        c: aiohttp.ClientSession,
    ) -> tuple[int, str, Any, json.JSONDecodeError | None]:
        async with c.get(url, headers=headers, allow_redirects=False) as response:
            raw = await response.read()
            payload: Any = None
            json_error: json.JSONDecodeError | None = None
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError as exc:
                json_error = exc
            return response.status, response.reason or "", payload, json_error

    status = 0
    reason = ""
    payload: Any = None
    json_error: json.JSONDecodeError | None = None
    if client is not None:
        try:
            status, reason, payload, json_error = await _fetch(client)
        except (aiohttp.ClientError, TimeoutError) as exc:
            cached = _read_cache(config.name)
            if cached:
                logger.debug("Falling back to stale cache for %s: %s", config.name, exc)
                return cached
            raise RuntimeError(f"Network error fetching models for {config.name}: {exc}") from exc
    else:
        try:
            async with _new_client_session() as _client:
                status, reason, payload, json_error = await _fetch(_client)
        except (aiohttp.ClientError, TimeoutError) as exc:
            cached = _read_cache(config.name)
            if cached:
                logger.debug("Falling back to stale cache for %s: %s", config.name, exc)
                return cached
            raise RuntimeError(f"Network error fetching models for {config.name}: {exc}") from exc

    if status == 401 or status == 403:
        cached = _read_cache(config.name)
        if cached:
            logger.debug("Auth error fetching %s; using cached snapshot", config.name)
            return cached
        error_detail = ""
        if isinstance(payload, dict):
            raw_error = payload.get("error") or payload.get("message", "")
            if isinstance(raw_error, dict):
                error_detail = raw_error.get("message", "")
            elif isinstance(raw_error, str):
                error_detail = raw_error
        elif isinstance(payload, str):
            error_detail = payload
        if error_detail:
            raise RuntimeError(
                f"Authentication error for {config.name}: {error_detail}. "
                f"Set {config.env_var} or /login for this provider."
            )
        raise RuntimeError(
            f"Authentication failed for {config.name}. "
            f"Set {config.env_var} or /login for this provider."
        )

    if status >= 500:
        cached = _read_cache(config.name)
        if cached:
            return cached
        raise RuntimeError(f"Server error {status} fetching models for {config.name}")

    if not 200 <= status < 400:
        cached = _read_cache(config.name)
        if cached:
            return cached
        raise RuntimeError(f"Failed to fetch models for {config.name}: {status} {reason}")

    if json_error is not None:
        cached = _read_cache(config.name)
        if cached:
            return cached
        raise RuntimeError(
            f"Invalid JSON from {config.name} /models: {json_error}"
        ) from json_error

    raw_models = _raw_model_list(payload, config.response_format)
    if not raw_models:
        cached = _read_cache(config.name)
        if cached:
            return cached
        raise RuntimeError(f"No models returned by {config.name} /models")

    # DeepAI returns a non-standard format: contextWindow, maxTokens, reasoning,
    # input (list), premier (bool), theosPerRequest (string). Normalize to the
    # standard shape _parse_models expects.
    if config.name == "deepai":
        raw_models = _normalize_deepai_models(raw_models)
    elif config.name == "agentastic":
        try:
            from ctx.ai.oauth.agentastic import normalize_agentastic_models

            raw_models = normalize_agentastic_models(raw_models)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Error normalizing agentastic models: %s", exc)

    if models_dev is None:
        models_dev = await _fetch_models_dev(client)

    catalog = CachedCatalog(
        provider=config.name,
        fetched_at=time.time(),
        models=_parse_models(raw_models, models_dev, provider=config.name),
    )
    # Register DeepAI context limits so they override the generic models.dev catalog
    if config.name == "deepai":
        try:
            from ctx.ai.oauth.deepai import register_deepai_model_limits

            register_deepai_model_limits()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Error registering deepai model limits: %s", exc)
    _write_cache(catalog)
    return catalog


# Public synchronous entry points
# -----------------------------------------------------------------------------


def _resolve_api_key(config: DynamicProviderConfig) -> str | None:
    # Delegate to the auth module so the env-var/stored-key priority lives in
    # exactly one place. Providers with api_key_optional (e.g. ollama) end
    # up with no key here; the caller is responsible for skipping the
    # Authorization header in that case.
    from ctx.ai.oauth.dynamic import get_dynamic_api_key

    return get_dynamic_api_key(config.name)


def get_provider_models(provider: str, *, force_refresh: bool = False) -> list[DynamicModelEntry]:
    """Return the cached/fetched model list for a single provider (sync)."""
    _ensure_dynamic_providers()
    config = DYNAMIC_PROVIDERS.get(provider)
    if config is None:
        return []

    # If not forcing a refresh, return cached models if they exist.
    # In an active event loop (like the Textual app), we must avoid blocking/asyncio.run()
    # and always return the cache.
    if not force_refresh:
        cached = _read_cache(config.name)
        if cached:
            try:
                asyncio.get_running_loop()
                return list(cached.models)
            except RuntimeError:
                # No running loop, fallback to TTL check
                if (time.time() - cached.fetched_at) < CACHE_TTL_SECONDS:
                    return list(cached.models)

    api_key = _resolve_api_key(config)
    try:
        catalog = asyncio.run(_async_fetch_catalog(config, api_key=api_key, force=force_refresh))
    except RuntimeError as exc:
        logger.debug("Provider %s unavailable: %s", provider, exc)
        # Fallback to cache on error
        cached = _read_cache(config.name)
        if cached:
            return list(cached.models)
        return []
    return list(catalog.models)


async def aget_provider_models(
    provider: str,
    *,
    force_refresh: bool = False,
    client: aiohttp.ClientSession | None = None,
    models_dev: dict[str, Any] | None = None,
) -> list[DynamicModelEntry]:
    """Async variant of :func:`get_provider_models`."""
    _ensure_dynamic_providers()
    config = DYNAMIC_PROVIDERS.get(provider)
    if config is None:
        return []
    api_key = _resolve_api_key(config)
    catalog = await _async_fetch_catalog(
        config, api_key=api_key, force=force_refresh, client=client, models_dev=models_dev
    )
    return list(catalog.models)


def refresh_provider(provider: str) -> int:
    """Force-refresh a single provider's cache. Returns number of models cached."""
    from ctx.ai.models import invalidate_all_models_cache

    invalidate_all_models_cache()
    _ensure_dynamic_providers()
    config = DYNAMIC_PROVIDERS.get(provider)
    if config is None:
        raise ValueError(f"Unknown dynamic provider: {provider}")
    api_key = _resolve_api_key(config)
    catalog = asyncio.run(_async_fetch_catalog(config, api_key=api_key, force=True))
    return len(catalog.models)


def refresh_all_providers() -> dict[str, int]:
    """Force-refresh every known dynamic provider. Returns {name: model_count}."""
    from ctx.ai.models import invalidate_all_models_cache

    invalidate_all_models_cache()
    _ensure_dynamic_providers()
    providers = list(DYNAMIC_PROVIDERS.items())
    if not providers:
        return {}

    async def _run() -> dict[str, int]:
        async with _new_client_session() as client:
            models_dev = await _fetch_models_dev(client)
            semaphore = asyncio.Semaphore(MAX_CONCURRENT_FETCHES)

            async def _one(name: str, config: DynamicProviderConfig) -> tuple[str, int]:
                async with semaphore:
                    api_key = _resolve_api_key(config)
                    try:
                        catalog = await _async_fetch_catalog(
                            config,
                            api_key=api_key,
                            force=True,
                            client=client,
                            models_dev=models_dev,
                        )
                        return name, len(catalog.models)
                    except RuntimeError as exc:
                        logger.debug("Skipping %s during refresh: %s", name, exc)
                        return name, 0

            return dict(await asyncio.gather(*(_one(name, cfg) for name, cfg in providers)))

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_run())
    else:
        # If already in an event loop (TUI), we cannot block with `asyncio.run`.
        # Fall back to a simpler sequential sync refresh to avoid crashing the UI.
        results: dict[str, int] = {}
        for name, config in providers:
            api_key = _resolve_api_key(config)
            try:
                catalog = asyncio.run(_async_fetch_catalog(config, api_key=api_key, force=True))
            except RuntimeError as exc:
                logger.debug("Skipping %s during refresh: %s", name, exc)
                results[name] = 0
                continue
            results[name] = len(catalog.models)
        return results


# =================================================================================================
# Integration with the static MODELS table
# =================================================================================================


def _model_api(entry: DynamicModelEntry, config: DynamicProviderConfig) -> ApiType:
    """The transport for one model: its own override, else the provider's."""
    if entry.api:
        try:
            return ApiType(entry.api)
        except ValueError:
            pass
    return config.api


def _to_static_model(
    provider: str, entry: DynamicModelEntry, *, cline_free_ids: set[str] | None = None
) -> Model:
    _ensure_dynamic_providers()
    config = DYNAMIC_PROVIDERS[provider]

    # Start with entry values
    max_tokens = entry.max_tokens
    supports_images = entry.supports_images
    supports_thinking = entry.supports_thinking
    context_window = entry.context_window
    is_free = entry.is_free
    # cline: free list overrides pricing heuristic (exact match)
    # cline_free_ids is passed from the loop scope when available to avoid
    # per-model I/O; fallback to process-wide cache.
    if provider == "cline":
        try:
            free_ids = cline_free_ids if cline_free_ids is not None else _get_cline_free_ids()
            if entry.id in free_ids:
                is_free = True
        except Exception:  # noqa: BLE001
            logger.debug("cline free-id lookup failed", exc_info=True)

    from ctx.ai.context_length import context_length_manager

    limits = context_length_manager.get_limits(entry.id, provider=provider)
    is_matched = (
        limits.context > 0
        or limits.output > 0
        or limits.supports_reasoning
        or limits.thinking_level_map is not None
        or entry.id in context_length_manager._limits
    )

    if is_matched:
        if context_window is None or context_window == 0:
            context_window = limits.context
        if max_tokens is None or max_tokens == 0:
            max_tokens = limits.output
        if not supports_thinking:
            supports_thinking = limits.supports_reasoning
        if not supports_images:
            supports_images = limits.supports_vision
        if context_window and max_tokens and context_window - max_tokens <= 8192:
            max_tokens = safe_max_output_tokens(context_window)

        supports_tools = limits.supports_tools
        supports_audio = limits.supports_audio
        thinking_level_map = entry.thinking_level_map or limits.thinking_level_map
    else:
        if context_window and max_tokens and context_window - max_tokens <= 8192:
            max_tokens = safe_max_output_tokens(context_window)
        # No catalog limits for this model: the provider entry is the only
        # place a per-model vision override can come from.
        if not supports_images:
            from ctx.ai.provider_catalog import get

            info = get(provider)
            supports_images = bool(info and info.sees_images(entry.id))
        supports_tools = True
        supports_audio = False
        thinking_level_map = entry.thinking_level_map

    if thinking_level_map and not supports_thinking:
        supports_thinking = True

    return Model(
        id=entry.id,
        provider=provider,
        # A per-model endpoint override wins: some gateways serve different
        # models on different transports (DeepAI: /responses vs /chat/
        # completions).
        api=_model_api(entry, config),
        base_url=config.base_url,
        max_tokens=max_tokens,
        supports_images=supports_images,
        supports_thinking=supports_thinking,
        thinking_level_map=thinking_level_map,
        context_window=context_window,
        supports_tools=supports_tools,
        supports_audio=supports_audio,
        is_free=is_free,
        hidden=entry.hidden,
    )


async def _aget_all_dynamic_models(force_refresh: bool = False) -> list[Model]:
    """Async batch fetch of all dynamic models."""
    _ensure_dynamic_providers()
    providers = list(DYNAMIC_PROVIDERS.keys())
    if not providers:
        return []

    async with _new_client_session() as client:
        models_dev = await _fetch_models_dev(client)
        semaphore = asyncio.Semaphore(MAX_CONCURRENT_FETCHES)

        async def _one(name: str) -> tuple[str, list[DynamicModelEntry]]:
            async with semaphore:
                try:
                    entries = await aget_provider_models(
                        name, force_refresh=force_refresh, client=client, models_dev=models_dev
                    )
                    return name, entries
                except RuntimeError as exc:
                    logger.debug("Skipping %s during model gather: %s", name, exc)
                    cached = _read_cache(name)
                    if cached:
                        return name, list(cached.models)
                    return name, []

        results = await asyncio.gather(*(_one(name) for name in providers))

    out: list[Model] = []
    for provider, entries in results:
        cids = _get_cline_free_ids() if provider == "cline" else None
        out.extend(_to_static_model(provider, e, cline_free_ids=cids) for e in entries)
    return out


def get_dynamic_models(force_refresh: bool = False) -> list[Model]:
    """Return all dynamic models converted to the static :class:`Model` shape."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_aget_all_dynamic_models(force_refresh=force_refresh))
    else:
        # In an active event loop (TUI), avoid blocking/asyncio.run.
        # Use the existing sequential path instead, which is cache-friendly.
        _ensure_dynamic_providers()
        out: list[Model] = []
        for provider in DYNAMIC_PROVIDERS:
            cids = _get_cline_free_ids() if provider == "cline" else None
            for entry in get_provider_models(provider, force_refresh=force_refresh):
                out.append(_to_static_model(provider, entry, cline_free_ids=cids))
        return out


def find_dynamic_model(model_id: str, provider: str | None = None) -> Model | None:
    """Look up a single model in the dynamic catalog (cache-only, sync)."""
    _ensure_dynamic_providers()
    providers: list[str]
    if provider:
        if provider not in DYNAMIC_PROVIDERS:
            return None
        providers = [provider]
    else:
        providers = list(DYNAMIC_PROVIDERS)

    for name in providers:
        cached = _read_cache(name)
        if cached is None:
            continue
        cids = _get_cline_free_ids() if name == "cline" else None
        for entry in cached.models:
            if entry.id == model_id:
                return _to_static_model(name, entry, cline_free_ids=cids)
    return None


def get_dynamic_provider_headers(provider: str) -> dict[str, str]:
    """Return the default headers a provider requires (e.g. Kilo banner)."""
    _ensure_dynamic_providers()
    config = DYNAMIC_PROVIDERS.get(provider)
    return dict(config.headers) if config else {}


async def _aget_all_dynamic_model_ids(force_refresh: bool = False) -> dict[str, list[str]]:
    """Async batch fetch of all dynamic model ids."""
    _ensure_dynamic_providers()
    providers = list(DYNAMIC_PROVIDERS.keys())
    if not providers:
        return {}

    async with _new_client_session() as client:
        models_dev = await _fetch_models_dev(client)
        semaphore = asyncio.Semaphore(MAX_CONCURRENT_FETCHES)

        async def _one(name: str) -> tuple[str, list[str]]:
            async with semaphore:
                try:
                    entries = await aget_provider_models(
                        name, force_refresh=force_refresh, client=client, models_dev=models_dev
                    )
                    return name, [m.id for m in entries]
                except RuntimeError as exc:
                    logger.debug("Skipping %s during id gather: %s", name, exc)
                    cached = _read_cache(name)
                    if cached:
                        return name, [m.id for m in cached.models]
                    return name, []

        return dict(await asyncio.gather(*(_one(name) for name in providers)))


def get_dynamic_model_ids(force_refresh: bool = False) -> dict[str, list[str]]:
    """Return ``{provider: [model_id, ...]}`` for the dynamic catalog."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_aget_all_dynamic_model_ids(force_refresh=force_refresh))
    else:
        _ensure_dynamic_providers()
        result: dict[str, list[str]] = {}
        for provider in DYNAMIC_PROVIDERS:
            result[provider] = [
                m.id for m in get_provider_models(provider, force_refresh=force_refresh)
            ]
        return result


async def _aget_all_models_with_dynamic(force_refresh: bool = False) -> list[Model]:
    if force_refresh:
        await _aget_all_dynamic_models(force_refresh=True)
    from ctx.ai.models import dedupe_models
    from ctx.ai.provider_catalog import get_all_catalog_models

    return dedupe_models(get_all_catalog_models())


def get_all_models_with_dynamic(force_refresh: bool = False) -> list[Model]:
    """Return the catalog merged with freshly-fetched dynamic models.

    Historically this appended ``get_dynamic_models`` on top of
    ``get_all_catalog_models``, duplicating every dynamic entry. The
    duplication is now removed: ``get_all_catalog_models`` is the single
    source of truth (it already reads the model_fetcher cache). When
    ``force_refresh`` is requested we refresh the dynamic cache first.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_aget_all_models_with_dynamic(force_refresh=force_refresh))
    else:
        if force_refresh:
            get_dynamic_models(force_refresh=True)
        from ctx.ai.models import dedupe_models
        from ctx.ai.provider_catalog import get_all_catalog_models

        return dedupe_models(get_all_catalog_models())


__all__ = [
    "CACHE_DIR_NAME",
    "CACHE_TTL_SECONDS",
    "DYNAMIC_PROVIDERS",
    "FETCH_TIMEOUT_SECONDS",
    "CachedCatalog",
    "DynamicModelEntry",
    "DynamicProviderConfig",
    "aget_provider_models",
    "find_dynamic_model",
    "get_all_models_with_dynamic",
    "get_cache_dir",
    "get_dynamic_model_ids",
    "get_dynamic_models",
    "get_dynamic_provider",
    "get_dynamic_provider_headers",
    "get_provider_models",
    "refresh_all_providers",
    "refresh_provider",
    "register_dynamic_provider",
]
