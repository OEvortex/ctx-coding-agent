"""Which model a system prompt is being built for.

Three decisions live here, and only these:

``model_family``       vendor family used to select a per-family overlay
``select_prompt_tier`` whether the model gets the full prompt or the LITE one
``register_model_overlay``  the short correction text a family receives

Family and tier are derived from the model id (and, as a fallback, the provider
label) rather than from a table of exact ids: catalog names change monthly, and
an exact-match table silently falls back to the wrong prompt when one does.
Overlays are content, so a product registers them; this module owns only the
lookup and the section that renders the result.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .registry import PromptEnv

FAMILY_ANTHROPIC = "anthropic"
FAMILY_OPENAI = "openai"
FAMILY_GOOGLE = "google"
FAMILY_OTHER = "other"

TIER_FULL = "full"
TIER_LITE = "lite"

#: Context windows at or below this get the LITE prompt even when the model is
#: not named in ``lite_models()``. Keep in mind the reverse case: the small,
#: fast models with the weakest instruction-following (haiku, nano, flash)
#: advertise large windows, so the ceiling alone is not the rule.
LITE_CONTEXT_CEILING = 64_000

#: Name components catalog vendors use for their small/fast tier. Matching a
#: component (not a substring, so ``gemini`` is not ``mini``) keeps the LITE
#: rule working for a new model without pinning its id. ``set_lite_models``
#: adds ids whose name says nothing about their size.
LITE_NAME_TOKENS: tuple[str, ...] = ("nano", "haiku", "flash", "mini", "lite", "small")

#: Lowercase markers per family, matched against id/provider components and as
#: a prefix. A token that appears anywhere in the path counts, so gateway ids
#: like ``anthropic/claude-sonnet-4`` or ``openrouter/google/gemini-2.5-flash``
#: resolve correctly.
_FAMILY_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (FAMILY_ANTHROPIC, ("claude", "anthropic")),
    (FAMILY_OPENAI, ("gpt", "chatgpt", "openai", "codex", "o1", "o3", "o4")),
    (FAMILY_GOOGLE, ("gemini", "gemma", "google", "palm")),
)

_COMPONENT = re.compile(r"[-/:._ ]")

_lite_models: tuple[str, ...] = ()
_overlays: dict[str, str] = {}

OVERLAY_HEADER = "# Model notes"


def model_family(model_id: str | None, provider: str | None = None) -> str:
    """Return the vendor family of ``model_id``, or ``FAMILY_OTHER``.

    The id is checked first and the provider label second: a gateway can serve
    another vendor's model, and the id always names the model itself.
    """
    for raw in (model_id, provider):
        text = (raw or "").strip().lower()
        if not text:
            continue
        parts = {p for p in _COMPONENT.split(text) if p}
        for family, markers in _FAMILY_MARKERS:
            if text.startswith(markers) or parts.intersection(markers):
                return family
    return FAMILY_OTHER


def lite_models() -> tuple[str, ...]:
    """Id prefixes that always get the LITE prompt."""
    return _lite_models


def set_lite_models(model_ids: list[str] | tuple[str, ...]) -> None:
    """Name small/fast models whose context window does not reveal their size.

    Prefix match, case-insensitive: ``"claude-haiku"`` covers every haiku
    release without pinning a version.
    """
    global _lite_models
    _lite_models = tuple(m.strip().lower() for m in model_ids if m and m.strip())


def select_prompt_tier(
    model_id: str | None,
    *,
    context_window: int | None = None,
    lite_ids: tuple[str, ...] | None = None,
    name_tokens: tuple[str, ...] | None = None,
) -> str:
    """Return ``TIER_LITE`` for small/fast models and ``TIER_FULL`` otherwise.

    Three signals, any of which is enough: a small-tier name component
    (``nano``, ``haiku``, ``mini``…), a configured id prefix, or a context
    window small enough that the full prompt is a large share of what the
    model can hold. A model nobody has described keeps the full prompt, which
    is the safer default for an unknown id.
    """
    ids = _lite_models if lite_ids is None else lite_ids
    tokens = LITE_NAME_TOKENS if name_tokens is None else name_tokens
    model = (model_id or "").strip().lower()
    if model:
        if any(model.startswith(prefix) for prefix in ids):
            return TIER_LITE
        components = {p for p in _COMPONENT.split(model) if p}
        if components.intersection(tokens):
            return TIER_LITE
    if context_window is not None and 0 < context_window <= LITE_CONTEXT_CEILING:
        return TIER_LITE
    return TIER_FULL


def register_model_overlay(family: str, text: str, *, replace: bool = False) -> None:
    """Attach ``text`` to ``family`` so only that family renders it.

    Overlay text is content: the product owns it and registers it once at
    startup. ``replace=True`` swaps an existing entry.
    """
    body = text.strip()
    if not body:
        _overlays.pop(family, None)
        return
    if family in _overlays and not replace:
        raise ValueError(f"overlay for {family!r} already registered")
    _overlays[family] = body


def unregister_model_overlay(family: str) -> None:
    _overlays.pop(family, None)


def model_overlays() -> dict[str, str]:
    return dict(_overlays)


def model_overlay(family: str) -> str:
    return _overlays.get(family, "")


def build_model_overlay_section(env: PromptEnv) -> str | None:
    """The ``# Model notes`` section, or ``None`` when the family has none."""
    text = model_overlay(model_family(env.model, env.model_provider))
    if not text:
        return None
    return f"{OVERLAY_HEADER}\n\n{text}"


__all__ = [
    "FAMILY_ANTHROPIC",
    "FAMILY_GOOGLE",
    "FAMILY_OPENAI",
    "FAMILY_OTHER",
    "LITE_CONTEXT_CEILING",
    "LITE_NAME_TOKENS",
    "OVERLAY_HEADER",
    "TIER_FULL",
    "TIER_LITE",
    "build_model_overlay_section",
    "lite_models",
    "model_family",
    "model_overlay",
    "model_overlays",
    "register_model_overlay",
    "select_prompt_tier",
    "set_lite_models",
    "unregister_model_overlay",
]
