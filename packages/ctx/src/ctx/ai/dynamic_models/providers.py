"""Shared state of the dynamic model catalog: config, entries and caches."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from ctx.ai.models import ApiType

logger = logging.getLogger(__name__)

CACHE_DIR_NAME = "models"
CACHE_TTL_SECONDS = 60 * 60 * 6
FETCH_TIMEOUT_SECONDS = 7.0
HTTP_CONNECTOR_LIMIT = 40
HTTP_CONNECTOR_LIMIT_PER_HOST = 20
MAX_CONCURRENT_FETCHES = 10

# In-memory cache for cline free ids to avoid per-model I/O
_CLINE_FREE_IDS: set[str] | None = None
_CLINE_FREE_IDS_AT: float = 0.0
_CLINE_FREE_IDS_MEM_TTL = 60.0


def _get_cline_free_ids() -> set[str]:
    global _CLINE_FREE_IDS, _CLINE_FREE_IDS_AT
    now = time.time()
    if _CLINE_FREE_IDS is not None and now - _CLINE_FREE_IDS_AT < _CLINE_FREE_IDS_MEM_TTL:
        return _CLINE_FREE_IDS
    try:
        from ctx.ai.oauth.cline import get_cline_free_model_ids

        ids = get_cline_free_model_ids()
        _CLINE_FREE_IDS = ids
        _CLINE_FREE_IDS_AT = now
        return ids
    except Exception:  # noqa: BLE001
        return _CLINE_FREE_IDS if _CLINE_FREE_IDS is not None else set()


@dataclass(frozen=True)
class DynamicProviderConfig:
    """Static metadata for a provider whose models are fetched at runtime."""

    name: str
    base_url: str
    env_var: str
    api: ApiType = field(default_factory=lambda: ApiType(ApiType.OPENAI_SDK))
    # Extra headers required by some gateways (e.g. Kilo's editor banner).
    headers: dict[str, str] = field(default_factory=dict)
    # If True, the provider does not check the Authorization header at all
    # (e.g. a local server like ollama). Requests are sent with no key.
    api_key_optional: bool = False
    # If True, the provider's ``/models`` catalog endpoint is publicly
    # accessible (no key required for discovery). Inference still needs a
    # real key; this only relaxes the auth gate for the catalog fetch.
    openmodelendpoint: bool = False
    # Path appended to base_url for the catalog (default "/models").
    models_endpoint: str = "/models"
    # Some gateways return a bare JSON array instead of ``{"data": [...]}``.
    response_format: str = "openai"  # "openai" | "bare_array"


def _build_dynamic_providers() -> dict[str, DynamicProviderConfig]:
    """Build the dynamic-provider registry from ``provider.yaml``.

    Every provider with a ``base_url`` becomes a dynamic provider. Extra
    request headers and the ``api_key_optional`` flag are passed through
    unchanged — they are how the catalog tells us "this provider does not
    require a key at all" (e.g. ollama). Custom providers registered via
    :func:`ctx.llm.provider_catalog.register_custom_provider` are included
    automatically because they live in the same catalog.
    """
    from ctx.ai.provider_catalog import list_providers, provider_api_type

    out: dict[str, DynamicProviderConfig] = {}
    for p in list_providers():
        if not p.base_url:
            continue
        out[p.slug] = DynamicProviderConfig(
            name=p.slug,
            base_url=p.base_url,
            env_var=p.api_key_env or "",
            api=provider_api_type(p),
            headers=dict(p.headers),
            api_key_optional=p.api_key_optional,
            openmodelendpoint=p.openmodelendpoint,
            models_endpoint=p.models_endpoint or "/models",
        )
    return out


# Built-in dynamic providers, derived from provider.yaml. Users can register
# more at runtime by calling :func:`register_dynamic_provider` before the first
# model lookup.
#
# NOTE: Initialised lazily to avoid a circular import at module load time:
# ``_build_dynamic_providers`` imports ``ai.provider_catalog`` which itself
# imports ``ai.models``. If we built the dict eagerly, importing
# ``ai.dynamic_models`` would trigger ``ai.provider_catalog`` before
# ``ai.models`` is fully initialised, producing a partially-initialised module
# cycle. Lazy initialisation keeps every ``ai.*`` module importable in any
# order.
_built_dynamic_providers = False


class _LazyProviderDict(dict):
    """Dict that populates itself from provider.yaml on first access."""

    def _ensure(self) -> None:
        _ensure_dynamic_providers()

    def __getitem__(self, key):
        self._ensure()
        return super().__getitem__(key)

    def __contains__(self, key):
        self._ensure()
        return super().__contains__(key)

    def get(self, key, default=None):
        self._ensure()
        return super().get(key, default)

    def keys(self):
        self._ensure()
        return super().keys()

    def values(self):
        self._ensure()
        return super().values()

    def items(self):
        self._ensure()
        return super().items()

    def __iter__(self):
        self._ensure()
        return super().__iter__()

    def __len__(self):
        self._ensure()
        return super().__len__()


DYNAMIC_PROVIDERS: dict[str, DynamicProviderConfig] = _LazyProviderDict()


def _ensure_dynamic_providers() -> None:
    """Populate :data:`DYNAMIC_PROVIDERS` on first use."""
    global _built_dynamic_providers
    if _built_dynamic_providers:
        return
    _built_dynamic_providers = True
    try:
        built = _build_dynamic_providers()
    except Exception:  # noqa: BLE001
        # During early import (e.g. pytest collection with a broken
        # provider.yaml) we prefer an empty registry over a crash.
        built = {}
    # Bypass the lazy wrapper's _ensure to avoid recursion.
    for _k, _v in built.items():
        dict.__setitem__(DYNAMIC_PROVIDERS, _k, _v)


def register_dynamic_provider(config: DynamicProviderConfig) -> None:
    """Register or replace a dynamic provider at runtime."""
    _ensure_dynamic_providers()
    DYNAMIC_PROVIDERS[config.name] = config


def get_dynamic_provider(name: str) -> DynamicProviderConfig | None:
    _ensure_dynamic_providers()
    return DYNAMIC_PROVIDERS.get(name)
