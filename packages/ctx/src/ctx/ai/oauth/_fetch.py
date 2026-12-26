"""The per-provider model-fetch contract.

A provider that needs its own model listing (a non-``/models`` RPC, a custom
auth header, a response shape the generic parser cannot read) describes it
here through :func:`model`, which registers it by slug when the module loads.
:func:`fetch_models` is the shared runner; :mod:`ctx.ai.model_fetcher`
dispatches to it.

Two shapes are supported:

- the default: GET ``{base_url}{models_endpoint}`` with ``auth()`` headers,
  apply ``normalizer`` if given, then parse with the spec's field names;
- the escape hatch: ``fetch(provider)`` returns :class:`FetchedModel` objects
  directly (devin's Connect-RPC call, codex's nested JSON payload).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from posixpath import normpath
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

from ctx.ai.model_cache import FetchedModel, _write_cache

logger = logging.getLogger(__name__)

#: Headers every JSON request carries.
DEFAULT_HEADERS: dict[str, str] = {"Accept": "application/json"}


@dataclass(frozen=True)
class ModelFetchSpec:
    """How one provider lists its models.

    ``auth`` returns the headers (auth included); ``None`` means "no auth".
    When it is omitted the runner falls back to a **default bearer auth**
    resolved from env / stored OAuth tokens, which is what the generic
    providers (cline, github-copilot, ...) rely on.

    ``normalizer`` rewrites the raw ``list[dict]`` for providers whose field
    names differ (deepai, agentastic) before the shared parser runs; the
    shared parser's field names are configurable via ``id_field`` and friends.

    ``fetch`` bypasses the JSON pipeline entirely and returns ``FetchedModel``
    objects; use it for RPC-shaped providers (devin) or nested payloads
    (codex).
    """

    slug: str
    auth: Callable[[], Mapping[str, str] | None] | None = None
    normalizer: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None
    id_field: str = "id"
    name_field: str = "name"
    context_field: str = "context_length"
    output_field: str = "max_completion_tokens"
    cooldown_minutes: int | None = None
    fetch: Callable[[Any], list[FetchedModel]] | None = None


_SPECS: dict[str, ModelFetchSpec] = {}
_MISSES: set[str] = set()


def model(**fields: Any) -> ModelFetchSpec:
    """Build and register a provider's stock spec.

    The oauth module that shapes its own listing owns the spec, so no plugin
    row repeats the provider list. :func:`builtin_spec` imports that module on
    demand, which is what runs this registration.
    """
    spec = ModelFetchSpec(**fields)
    _SPECS[spec.slug] = spec
    _MISSES.discard(spec.slug)
    return spec


def _candidate_modules(slug: str) -> list[str]:
    normalized = slug.replace("-", "_")
    candidates = [f"ctx.ai.oauth.{normalized}"]
    tail = normalized.rsplit("_", 1)[-1]
    if tail != normalized:
        candidates.append(f"ctx.ai.oauth.{tail}")
    return candidates


def builtin_spec(slug: str) -> ModelFetchSpec | None:
    """The stock spec for ``slug``, importing its oauth module if needed."""
    spec = _SPECS.get(slug)
    if spec is not None or slug in _MISSES:
        return spec
    import importlib

    for module_name in _candidate_modules(slug):
        try:
            importlib.import_module(module_name)
        except ImportError:
            continue
        spec = _SPECS.get(slug)
        if spec is not None:
            return spec
    _MISSES.add(slug)
    return None


def _default_auth(provider: Any) -> dict[str, str]:
    """Bearer auth for the generic path: env key, stored key, or stored OAuth token."""
    key = None
    if provider.api_key_env:
        import os

        key = os.environ.get(provider.api_key_env)
    if not key:
        try:
            from ctx.ai.oauth.dynamic import get_dynamic_api_key

            key = get_dynamic_api_key(provider.slug)
        except Exception:  # noqa: BLE001
            logger.debug("dynamic api key lookup failed", exc_info=True)
    if not key and provider.api_key_optional:
        key = "ctx-local"
    if not key or key == "ctx-local":
        return {}
    return {"Authorization": f"Bearer {key}"}


def _raw_model_list(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [m for m in payload if isinstance(m, dict)]
    if isinstance(payload, dict):
        for key in ("data", "models", "results"):
            val = payload.get(key)
            if isinstance(val, list):
                return [m for m in val if isinstance(m, dict)]
    return []


def _request_json(url: str, headers: Mapping[str, str]) -> Any:
    """GET ``url`` with the stdlib client and decode JSON.

    This path is synchronous and is called from sync-only code (the catalog,
    slash commands), so an async HTTP client cannot be used here without a
    running event loop.
    """
    parts = urlsplit(url)
    path = parts.path
    if ".." in path:
        # The old client collapsed dot segments (e.g. freepi's
        # "/v1/../client-version" -> "/client-version"); urllib does not.
        path = normpath(path)
    request = Request(
        urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment)),
        # Avoid gzip/deflate payloads: urllib does not transparently decompress.
        headers={**headers, "Accept-Encoding": "identity"},
    )
    with urlopen(request, timeout=10.0) as resp:
        if resp.status >= 400:
            raise OSError(f"HTTP {resp.status}")
        return json.loads(resp.read().decode("utf-8"))  # type: ignore[no-any-return]


def run_in_thread(coro: Any) -> Any:
    """Run an async callable from a sync context, loop or no loop.

    ``asyncio.run`` raises inside a running loop (the TUI runs one), so a
    worker thread owns the event loop in that case.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro())
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro()).result()


def _fetch_json(spec: ModelFetchSpec, provider: Any) -> list[FetchedModel]:
    if not provider.fetch_models or not provider.base_url:
        return []
    base = provider.base_url.rstrip("/")
    url = f"{base}{provider.models_endpoint}"
    headers = {**DEFAULT_HEADERS, **getattr(provider, "headers", {})}
    auth = spec.auth() if spec.auth is not None else _default_auth(provider)
    if auth:
        headers.update(auth)
    try:
        payload = _request_json(url, headers)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Error fetching models for %s: %s", provider.slug, exc)
        return []
    raw_models = _raw_model_list(payload)
    if not raw_models:
        return []
    if spec.normalizer is not None:
        try:
            raw_models = spec.normalizer(raw_models)
        except Exception:  # noqa: BLE001
            logger.debug("%s model normalize failed", provider.slug, exc_info=True)
    from ctx.ai.model_fetcher import _parse_models

    parser_config = provider.model_parser
    # The spec's field names win, so a provider can name its columns without
    # touching the catalog's shared parser config.
    parser_config = type(parser_config)(
        array_path=parser_config.array_path,
        id_field=spec.id_field,
        name_field=spec.name_field,
        context_field=spec.context_field,
        output_field=spec.output_field,
        cooldown_minutes=parser_config.cooldown_minutes,
        flatten_field=parser_config.flatten_field,
    )
    return _parse_models(raw_models, parser_config, provider_slug=provider.slug)


def fetch_models(spec: ModelFetchSpec, provider: Any) -> list[FetchedModel]:
    """List ``provider``'s models through ``spec`` and write the cache."""
    if spec.fetch is not None:
        try:
            models = spec.fetch(provider)
        except Exception:  # noqa: BLE001
            logger.debug("Error fetching models for %s", provider.slug, exc_info=True)
            return []
    else:
        models = _fetch_json(spec, provider)
    cooldown = spec.cooldown_minutes
    if cooldown is None:
        cooldown = provider.model_parser.cooldown_minutes
    _write_cache(provider.slug, models, cooldown)
    return models


__all__ = [
    "DEFAULT_HEADERS",
    "ModelFetchSpec",
    "builtin_spec",
    "fetch_models",
    "model",
    "run_in_thread",
]
