"""Model catalog (CLI 0.3.61): fetch, free/metered classification, context limits."""

from __future__ import annotations

import json
import re
from typing import Any

from .constants import MAX_JSON_BYTES, MODELS_TIMEOUT, PATH_MODELS
from .credentials import load_deepai_credentials
from .errors import DeepAIHTTPError
from .http import _request

#: Last catalog-fetch failure, for diagnostics (``""`` = last fetch was fine).
_last_models_error: str = ""

_THEOS_AMOUNT = re.compile(r"^\d+(?:\.\d+)?$")
_MODEL_ID = re.compile(r"[a-zA-Z0-9_.-]{1,128}")


def get_last_models_error() -> str:
    """Why the last :func:`list_deepai_models_sync` returned nothing."""
    return _last_models_error


def _is_theos_amount(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value >= 0 and value == value and value != float("inf")
    return isinstance(value, str) and bool(_THEOS_AMOUNT.fullmatch(value))


def _amount_is_nonzero(value: Any) -> bool:
    """``"0"``, ``"0.00"`` and numeric ``0`` are free; anything else costs."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) != 0.0
    return bool(re.search(r"[1-9]", str(value)))


def is_deepai_model_metered(model: dict[str, Any], premier: bool) -> bool:
    """CLI ``isDeepAIModelMetered`` rule.

    An explicit per-request price wins; otherwise per-second rates decide;
    when neither is a valid amount the catalog's ``premier`` flag is all we
    know. A price is metered when it contains a non-zero digit (``"0"`` free).
    """
    amount = model.get("theosPerRequest")
    if _is_theos_amount(amount):
        return _amount_is_nonzero(amount)
    rates = model.get("theosPerSecond")
    if isinstance(rates, dict) and rates:
        values = list(rates.values())
        if all(_is_theos_amount(rate) for rate in values):
            return any(_amount_is_nonzero(rate) for rate in values)
    return premier


def list_deepai_models_sync() -> list[dict[str, Any]]:
    """Fetch the model list from DeepAI Code with the lane headers.

    Returns dicts with ``id``, ``name``, ``context_length``, ``max_tokens``,
    ``supports_images``, ``supports_thinking``, ``api`` and ``is_free``. The
    upstream returns ``contextWindow``, ``maxTokens``, ``reasoning``, ``input``
    (list), ``premier`` (bool), ``theosPerRequest`` (string cost),
    ``theosPerSecond`` (per-thinking-level rates) and ``api`` (per-model
    endpoint, e.g. ``openai-responses``).

    Mirrors the CLI's catalog validation: ``gpt-oss-120b`` is filtered, ids
    must match ``[a-zA-Z0-9_.-]{1,128}``, context/max-token bounds are
    validated, only ``api: openai-responses`` may carry ``api``, and the
    ``deepseek-v4.1-flash`` name is normalized.
    """
    global _last_models_error

    creds = load_deepai_credentials()
    if creds is None:
        _last_models_error = "no DeepAI credentials"
        return []

    try:
        status, raw = _request(
            creds, "GET", PATH_MODELS, timeout=MODELS_TIMEOUT, op="model catalog"
        )
    except DeepAIHTTPError as exc:
        _last_models_error = str(exc)
        return []
    except Exception as exc:  # noqa: BLE001
        _last_models_error = f"{type(exc).__name__} fetching /models: {exc}"
        return []
    if not 200 <= status < 300:
        detail = raw[: min(len(raw), MAX_JSON_BYTES, 200)].decode("utf-8", "replace").strip()
        _last_models_error = f"HTTP {status} from /models: {detail}"
        return []
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        _last_models_error = f"invalid JSON from /models: {exc}"
        return []
    _last_models_error = ""

    raw_models: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        val = payload.get("models")
        if isinstance(val, list):
            raw_models = [m for m in val if isinstance(m, dict)]
    elif isinstance(payload, list):
        raw_models = [m for m in payload if isinstance(m, dict)]

    models: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in raw_models:
        model_id = str(m.get("id") or "")
        if (
            not model_id
            or model_id in seen
            or model_id == "gpt-oss-120b"
            or not _MODEL_ID.fullmatch(model_id)
        ):
            continue
        seen.add(model_id)

        input_mods = m.get("input") or []
        if not isinstance(input_mods, list) or not input_mods:
            input_mods = ["text"]

        try:
            context_length = int(m.get("contextWindow") or 0)
            max_tokens = int(m.get("maxTokens") or 0)
        except (TypeError, ValueError):
            continue
        if context_length <= 0 or max_tokens <= 0 or max_tokens > context_length:
            continue

        api = m.get("api")
        if api is not None and api != "openai-responses":
            continue

        premier = bool(m.get("premier", False))
        is_free = not is_deepai_model_metered(m, premier)
        name = str(m.get("name") or model_id)
        if model_id == "deepseek-v4.1-flash" and name == "DeepSeek V4.1 Flash":
            name = "DeepSeek V4.1 Flash 1017"

        models.append(
            {
                "id": model_id,
                "name": name,
                "max_tokens": max_tokens,
                "context_length": context_length,
                "supports_images": "image" in input_mods,
                "supports_thinking": bool(m.get("reasoning", False)),
                "api": str(api or ""),
                "is_free": is_free,
            }
        )
    return models


def register_deepai_model_limits() -> None:
    """Register DeepAI model context limits with the ContextLengthManager."""
    raw = list_deepai_models_sync()
    if not raw:
        return

    from ctx.ai.context_length import TokenLimits, context_length_manager

    for m in raw:
        model_id = m.get("id")
        if not model_id:
            continue
        limits = TokenLimits(
            context=int(m.get("context_length") or 0),
            output=int(m.get("max_tokens") or 0),
            supports_reasoning=bool(m.get("supports_thinking", False)),
            supports_vision=bool(m.get("supports_images", False)),
            supports_tools=True,
            supports_audio=False,
        )
        context_length_manager._provider_limits.setdefault("deepai", {})[model_id] = limits
        context_length_manager._provider_limits["deepai"][model_id.lower()] = limits
        context_length_manager._limits[model_id] = limits
        context_length_manager._limits[model_id.lower()] = limits
