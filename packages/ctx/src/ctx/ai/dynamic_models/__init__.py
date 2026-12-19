"""
Dynamic model fetching and caching for OpenAI-compatible providers.

Many modern LLM gateways (Kilo, OpenCode Zen, Airouter, TokenRouter, etc.) expose
their model catalog via the standard OpenAI ``GET /v1/models`` endpoint and rotate
it frequently. Hard-coding a model list in ``models.py`` would go stale the same
day it ships, so this module:

1. Derives :data:`DYNAMIC_PROVIDERS` from ``provider.yaml`` — every provider
   with a ``base_url`` becomes a dynamic provider. Providers with
   ``api_key_optional: true`` (e.g. ollama) are recognized as not requiring
   any key.
2. Fetches ``<base_url>/models`` on demand with short retries.
3. Persists the result to ``~/.ctx/models/<provider>.json`` with a TTL so
   the UI stays responsive when the network is slow or offline.
4. Falls back to the cached snapshot on network failure (stale-while-revalidate).
5. Filters free vs. paid models using a dual heuristic:

   - For providers that expose pricing (Kilo/OpenRouter-style), a model is free
     iff ``cost.input == 0 and cost.output == 0`` (or its name contains
     ``"free"``).
   - For providers without pricing (OpenCode Zen, etc.), a model is free iff
     its name contains ``"free"`` (case-insensitive).

The fetched catalog is merged into the static ``MODELS`` table by
:func:`get_all_models` so the rest of ctx (model picker, runtime, etc.) does
not need to know the difference.
"""

from __future__ import annotations

from .cache import CachedCatalog, _read_cache, _write_cache  # noqa: F401
from .entries import CATALOG_SCHEMA_VERSION, DynamicModelEntry  # noqa: F401
from .fetch import (
    aget_provider_models,
    find_dynamic_model,
    get_all_models_with_dynamic,
    get_dynamic_model_ids,
    get_dynamic_models,
    get_dynamic_provider_headers,
    get_provider_models,
    refresh_all_providers,
    refresh_provider,
)
from .models_dev import DEEPAI_REASONING_EFFORTS, ApiType, _normalize_deepai_models  # noqa: F401
from .providers import (
    DYNAMIC_PROVIDERS,
    DynamicProviderConfig,
    get_dynamic_provider,
    register_dynamic_provider,
)

__all__ = [
    "DYNAMIC_PROVIDERS",
    "CachedCatalog",
    "DynamicModelEntry",
    "DynamicProviderConfig",
    "aget_provider_models",
    "find_dynamic_model",
    "get_all_models_with_dynamic",
    "get_dynamic_model_ids",
    "get_dynamic_models",
    "get_dynamic_provider",
    "get_dynamic_provider_headers",
    "get_provider_models",
    "refresh_all_providers",
    "refresh_provider",
    "register_dynamic_provider",
]
