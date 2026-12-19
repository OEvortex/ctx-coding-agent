"""A model entry and a provider's serialized catalog snapshot."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class DynamicModelEntry:
    """A single model returned by a dynamic provider's /models endpoint."""

    id: str
    name: str
    context_window: int | None = None
    max_tokens: int | None = None
    supports_images: bool = False
    supports_thinking: bool = False
    thinking_level_map: dict[str, str | None] | None = None
    is_free: bool = False
    pricing_known: bool = False  # False = name-based free detection only
    hidden: bool = False  # provider visibility: "hide" — picker-excluded
    # Per-model transport override (an ``ApiType`` value, e.g.
    # "openai-responses"). None = the provider's own api type. Some gateways
    # split models across endpoints: DeepAI serves only ``api:
    # openai-responses`` models on /responses and 400s everything else there.
    api: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, m: dict[str, Any]) -> DynamicModelEntry:
        context_window = m.get("context_window")
        if context_window is None:
            context_window = m.get("context_length")
        max_tokens = m.get("max_tokens")
        if max_tokens is None:
            max_tokens = m.get("max_output_tokens")
        raw_value = m.get("raw")

        return cls(
            id=str(m.get("id", "")),
            name=str(m.get("name", m.get("id", ""))),
            context_window=int(context_window) if context_window is not None else None,
            max_tokens=int(max_tokens) if max_tokens is not None else None,
            supports_images=bool(m.get("supports_images", False)),
            supports_thinking=bool(m.get("supports_thinking", False)),
            thinking_level_map=m.get("thinking_level_map"),
            is_free=bool(m.get("is_free", False)),
            pricing_known=bool(m.get("pricing_known", False)),
            hidden=bool(m.get("hidden", False)),
            api=m.get("api") or None,
            raw=raw_value if isinstance(raw_value, dict) else {},
        )


#: Bump when catalog parsing changes shape (capabilities, endpoints, pricing):
#: snapshots written by an older build are refetched instead of serving stale
#: capabilities for up to :data:`CACHE_TTL_SECONDS`.
CATALOG_SCHEMA_VERSION = 2
CATALOG_SCHEMA_VERSION = 2


@dataclass
class CachedCatalog:
    """Serialized snapshot of a provider's model catalog."""

    provider: str
    fetched_at: float
    models: list[DynamicModelEntry]

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "fetched_at": self.fetched_at,
            "version": CATALOG_SCHEMA_VERSION,
            "models": [asdict(m) for m in self.models],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CachedCatalog:
        if int(data.get("version", 1)) != CATALOG_SCHEMA_VERSION:
            raise ValueError("catalog written by an older schema")
        models_data = data.get("models", [])
        models = [
            DynamicModelEntry.from_dict(m)
            for m in models_data
            if isinstance(m, dict) and m.get("id")
        ]
        return cls(
            provider=data.get("provider", ""),
            fetched_at=float(data.get("fetched_at", 0.0)),
            models=models,
        )


# =================================================================================================
# Cache IO
# =================================================================================================
