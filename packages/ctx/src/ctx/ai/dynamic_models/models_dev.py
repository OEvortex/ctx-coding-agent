"""Reading and parsing the models.dev catalog."""

from __future__ import annotations

import contextlib
import json
import time
from typing import Any

import aiohttp

from ctx.ai.models import ApiType

from .cache import get_cache_dir
from .providers import logger


def _parse_pricing(raw: dict[str, Any]) -> tuple[float, float, bool]:
    """Extract (input_cost, output_cost, pricing_known) from a raw model entry."""
    pricing = raw.get("pricing")
    if not isinstance(pricing, dict):
        return 0.0, 0.0, False
    try:
        prompt = float(pricing.get("prompt", 0) or 0)
        completion = float(pricing.get("completion", 0) or 0)
    except (TypeError, ValueError):
        return 0.0, 0.0, False
    return prompt, completion, True


def _supports_images(raw: dict[str, Any]) -> bool:
    arch = raw.get("architecture")
    if isinstance(arch, dict):
        modalities = arch.get("input_modalities")
        if isinstance(modalities, list) and "image" in modalities:
            return True
    modalities = raw.get("input_modalities")
    return isinstance(modalities, list) and "image" in modalities


def _flatten_entry(raw: dict[str, Any]) -> dict[str, Any]:
    """Hoist a nested model object up to the top level.

    Codex returns ``{"model": {...}, "providers": [...]}`` -- the model fields
    (slug, context window, modalities) sit one level down, where every reader
    in :func:`_parse_models` looks for them at the top. Outer keys win, so a
    provider that already reports flat fields is untouched.
    """
    nested = raw.get("model")
    flat = dict(nested) if isinstance(nested, dict) else {}
    flat.update({k: v for k, v in raw.items() if k != "model"})
    # Codex names its display label display_name; _entry_name reads "name".
    if "name" not in flat and isinstance(flat.get("display_name"), str):
        flat["name"] = flat["display_name"]
    # _parse_models reads the OpenAI key names; Codex uses its own.
    if "context_length" not in flat and isinstance(flat.get("context_window"), int):
        flat["context_length"] = flat["context_window"]
    if "max_completion_tokens" not in flat and isinstance(flat.get("max_output_tokens"), int):
        flat["max_completion_tokens"] = flat["max_output_tokens"]
    # Codex publishes effort tiers as supported_reasoning_levels; convert to
    # the models.dev reasoning_options shape so thinking_level_map is built.
    if "reasoning_options" not in flat and isinstance(
        flat.get("supported_reasoning_levels"), list
    ):
        efforts = [
            str(level["effort"])
            for level in flat["supported_reasoning_levels"]
            if isinstance(level, dict) and level.get("effort")
        ]
        if efforts:
            flat["reasoning_options"] = [{"type": "effort", "values": efforts}]
    # FreePi marks gated models with "unavailable": true; keep them resolvable
    # but out of pickers, same as Codex's visibility:"hide".
    if flat.get("unavailable") is True:
        flat["visibility"] = "hide"
    return flat


def _entry_id(raw: dict[str, Any]) -> str:
    # "slug" first: Codex's "id" is an opaque UUID, the slug is the model name
    # you actually pass to the API. Providers using OpenAI's shape have no slug.
    for key in ("slug", "id", "name", "model"):
        value = raw.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _entry_name(raw: dict[str, Any], model_id: str) -> str:
    # FreePi repeats its marketing line in "name" ("Particle-1 · 🔥 Free
    # Unlimited: limited time") and keeps the plain label in display_name.
    display = raw.get("display_name")
    if isinstance(display, str) and display.strip():
        return display.strip()
    name = raw.get("name")
    if isinstance(name, str) and name and name != model_id:
        # Some providers prefix the name with the model id; strip it.
        if name.startswith(f"{model_id}:"):
            candidate = name.split(":", 1)[1].strip()
            if candidate:
                return candidate
        return name
    return model_id


def _entry_api(raw: dict[str, Any]) -> str | None:
    """Per-model endpoint override (an ``ApiType`` value), if the provider sets one.

    DeepAI's catalog carries ``api: openai-responses`` on the models that must
    be called through /responses. Unknown values are ignored: a typo in a
    provider catalog must not redirect a model to a transport we don't have.
    """
    value = raw.get("api") or raw.get("endpoint_type")
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    if value in ApiType._VALUES:
        return value
    return None


#: Reasoning-effort tiers the DeepAI upstream accepts on ``reasoning_effort``.
#: The desktop sends ``"none"`` when thinking is off and the chosen tier
#: otherwise; the catalog itself never advertises them, so they are declared
#: here rather than inferred from the (now absent) ``theosPerSecond`` table.
DEEPAI_REASONING_EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")


def _normalize_deepai_models(raw_models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Transform DeepAI's API response to the standard format _parse_models expects.

    DeepAI returns: contextWindow, maxTokens, reasoning, input (list),
    premier (bool), theosPerRequest (string), theosPerSecond (per-level rates).
    This maps them to context_length, max_completion_tokens, supports_reasoning,
    modalities, etc., and applies the desktop's free-model rule.
    """
    normalized: list[dict[str, Any]] = []
    for m in raw_models:
        if not isinstance(m, dict):
            continue
        entry = dict(m)
        # Map contextWindow -> context_length
        if "contextWindow" in entry and "context_length" not in entry:
            entry["context_length"] = entry.pop("contextWindow")
        # Map maxTokens -> max_completion_tokens
        if "maxTokens" in entry and "max_completion_tokens" not in entry:
            entry["max_completion_tokens"] = entry.pop("maxTokens")
        # Map reasoning -> supports_reasoning
        if "reasoning" in entry and "supports_reasoning" not in entry:
            entry["supports_reasoning"] = entry.pop("reasoning")
        # DeepAI's catalog never publishes reasoning_options, so every thinking
        # model would resolve to the "default" level and no reasoning_effort
        # would ever reach the wire — the picker would offer nothing and the
        # model's thinking depth could not be controlled. The upstream accepts
        # the effort tiers the desktop sends (none/low/high/xhigh/max verified
        # against the live API; medium is the same wire field).
        if entry.get("supports_reasoning") and "reasoning_options" not in entry:
            entry["reasoning_options"] = [
                {"type": "effort", "values": list(DEEPAI_REASONING_EFFORTS)}
            ]
        # Map input list -> modalities
        if "input" in entry and isinstance(entry["input"], list):
            entry["modalities"] = {"input": entry.pop("input")}
        # Same rule as the desktop (isDeepAIModelMetered): an explicit
        # per-request price wins, else any per-second rate, else ``premier``.
        # A price is free only when it has no non-zero digit ("0", "0.00").
        from ctx.ai.oauth.deepai import is_deepai_model_metered

        premier = bool(entry.get("premier", False))
        entry["is_free"] = not is_deepai_model_metered(entry, premier)
        normalized.append(entry)
    return normalized


def _is_free_model(
    name: str, prompt_cost: float, completion_cost: float, pricing_known: bool
) -> bool:
    """Dual free-model heuristic (zero-cost pricing or "free" keyword)."""
    name_lower = name.lower()
    has_free_keyword = "free" in name_lower
    if pricing_known:
        zero_cost = prompt_cost == 0.0 and completion_cost == 0.0
        return zero_cost or has_free_keyword
    return has_free_keyword


def _raw_model_list(payload: Any, response_format: str) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [m for m in payload if isinstance(m, dict)]
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            return [m for m in data if isinstance(m, dict)]
        models = payload.get("models")
        if isinstance(models, list):
            return [m for m in models if isinstance(m, dict)]
    return []


# Models.dev specifications URL
MODELS_DEV_URL = "https://models.dev/models.json"

# In-memory cache for models.dev to avoid re-reading/parsing per provider.
_models_dev_mem: dict[str, Any] | None = None
_models_dev_mem_at: float = 0.0


async def _fetch_models_dev(client: aiohttp.ClientSession | None = None) -> dict[str, Any]:
    global _models_dev_mem, _models_dev_mem_at
    # Reuse in-memory cache for 1 hour to avoid repeated disk/IO in batch fetches.
    if _models_dev_mem is not None and (time.time() - _models_dev_mem_at) < 3600:
        return _models_dev_mem

    from ctx.core import store

    try:
        cached = store.get_catalog("modelsdev")
        if cached is not None:
            row = (
                store.read()
                .execute("SELECT fetched_at FROM catalog WHERE name = 'modelsdev'")
                .fetchone()
            )
            # Cache for 24 hours
            if row and (time.time() - float(row["fetched_at"])) < (60 * 60 * 24):
                _models_dev_mem = cached
                _models_dev_mem_at = time.time()
                return cached
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to read models.dev cache: %s", exc)

    async def _do_fetch(c: aiohttp.ClientSession) -> dict[str, Any] | None:
        try:
            async with c.get(MODELS_DEV_URL, allow_redirects=False) as response:
                if 200 <= response.status < 400:
                    data = await response.json(content_type=None)
                    with contextlib.suppress(Exception):
                        store.put_catalog("modelsdev", data)
                    _models_dev_mem = data
                    _models_dev_mem_at = time.time()
                    return data
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed to fetch models.dev: %s", exc)
        return None

    if client is not None:
        fetched = await _do_fetch(client)
        if fetched is not None:
            return fetched
    else:
        from .fetch import _new_client_session

        try:
            async with _new_client_session() as _client:
                fetched = await _do_fetch(_client)
                if fetched is not None:
                    return fetched
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed to fetch models.dev: %s", exc)

    if _models_dev_mem is not None:
        return _models_dev_mem
    return {}


def _read_models_dev_sync() -> dict[str, Any]:
    """Merge both models.dev caches: flat specs + effort metadata.

    The ``models.json`` file only holds specs, while ``models_dev_limits.json``
    holds the ``reasoning_options`` block that carries effort metadata. Both
    are flattened and merged; the limits spec wins because it is the only one
    that can carry a ``reasoning_options`` block.
    """
    flat = _load_flat_models_dev()
    limits = _load_limits_models_dev()
    if not flat:
        return limits
    if not limits:
        return flat
    merged = dict(flat)
    merged.update(limits)
    return merged


def _load_flat_models_dev() -> dict[str, Any]:
    path = get_cache_dir() / "models_dev.json"
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        logger.debug("models_dev flat cache read failed", exc_info=True)
    return {}


def _load_limits_models_dev() -> dict[str, Any]:
    """Flatten the nested models.dev limits cache into ``model_id -> spec``.

    ``models_dev_limits.json`` is written by :mod:`ctx.ai.context_length` and
    nests specs per provider, so ``grok-4.5`` sits under ``xai``. The flat
    ``models.json`` spells the same model ``"xai/grok-4.5"``, so both the bare
    id and the provider-prefixed id are emitted; that is what lets the two
    caches merge instead of sitting side by side under different keys.
    """
    from ctx.core.paths import get_config_dir

    path = get_config_dir() / "models_dev_limits.json"
    data: Any = None
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(data, dict):
        return {}
    flat: dict[str, Any] = {}
    for provider_name, provider_data in data.items():
        if not isinstance(provider_data, dict):
            continue
        models = provider_data.get("models")
        if not isinstance(models, dict):
            continue
        for model_id, model_info in models.items():
            if not isinstance(model_info, dict):
                continue
            flat[model_id] = model_info
            prefixed = f"{provider_name}/{model_id}"
            flat.setdefault(prefixed, model_info)
    return flat


def _find_spec_in_models_dev(
    model_id: str, models_dev: dict[str, Any], provider: str | None = None
) -> dict[str, Any] | None:
    model_id_lower = model_id.lower()
    p_lower = provider.lower() if provider else None

    # 1. Provider-prefixed check if provider given
    if p_lower:
        prefixed = f"{p_lower}/{model_id_lower}"
        if prefixed in models_dev and isinstance(models_dev[prefixed], dict):
            return models_dev[prefixed]

    # 2. Check exact key match in models_dev
    if model_id_lower in models_dev and isinstance(models_dev[model_id_lower], dict):
        return models_dev[model_id_lower]
    if model_id in models_dev and isinstance(models_dev[model_id], dict):
        return models_dev[model_id]

    # 3. Check stripped free / preview / latest suffix
    for suffix in ("-free", "_free", "-preview", "-latest"):
        if model_id_lower.endswith(suffix):
            stem = model_id_lower[: -len(suffix)]
            if stem in models_dev and isinstance(models_dev[stem], dict):
                return models_dev[stem]
            if p_lower and f"{p_lower}/{stem}" in models_dev:
                return models_dev[f"{p_lower}/{stem}"]

    # 4. Strip vendor / organization prefix
    if "/" in model_id_lower:
        bare = model_id_lower.split("/", 1)[1]
        if bare in models_dev and isinstance(models_dev[bare], dict):
            return models_dev[bare]

    # 5. Nested provider structure check and fallback scan
    for key, spec in models_dev.items():
        if not isinstance(spec, dict):
            continue
        models_sub = spec.get("models")
        if isinstance(models_sub, dict):
            for sub_id, sub_spec in models_sub.items():
                if isinstance(sub_spec, dict):
                    sub_id_lower = sub_id.lower()
                    if sub_id_lower == model_id_lower:
                        return sub_spec
                    if "/" in sub_id_lower and sub_id_lower.split("/", 1)[1] == model_id_lower:
                        return sub_spec

        key_lower = key.lower()
        if key_lower == model_id_lower:
            return spec
        if "/" in key_lower:
            parts = key_lower.split("/", 1)
            if parts[1] == model_id_lower:
                return spec
    return None
