"""Whether a provider compiles a tool grammar, resolved cheapest answer first.

A grammar constrains decoding only when the endpoint actually compiles it.
Support is uneven and mostly undocumented, so it is never assumed from a
provider's family or a model's name:

1. **Declared.** ``supports_grammar: true`` or ``false`` in a provider entry is
   authoritative. It is also the only way to say *true*: a gateway can accept
   the field and quietly ignore it, so a grammar that is silently not enforced
   is indistinguishable from one that is, and only a person can vouch for a
   gateway that compiles.
2. **Learned.** An endpoint that answers 400 while naming the grammar field is
   remembered for the life of the process (see ``ctx.ai.sdk.openai``), which
   re-sends the request without the grammar and strips it from then on.
3. **Unknown.** Otherwise the grammar is sent: it costs nothing where it is
   compiled, and one retried request where it is not.

The cache lives in process memory rather than on disk on purpose. A gateway
that starts compiling Lark after an upgrade should not stay marked unsupported
until a file expires; one extra request per session is cheaper than being
wrong for a week.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

#: ``(provider, base_url, model)`` triples that answered 400 for a grammar.
_UNSUPPORTED: set[tuple[str, str, str]] = set()


def _key(provider: str | None, base_url: str | None, model: str | None) -> tuple[str, str, str]:
    return (
        (provider or "").strip().lower(),
        (base_url or "").strip().rstrip("/").lower(),
        (model or "").strip(),
    )


def declared(provider: str | None) -> bool | None:
    """The provider entry's own answer, or ``None`` when it does not say."""
    if not provider:
        return None
    from ctx.ai.provider_catalog import get

    info = get(provider)
    return info.supports_grammar if info else None


def supports(provider: str | None, base_url: str | None, model: str | None) -> bool:
    """Whether to attach a grammar for this endpoint and model."""
    answer = declared(provider)
    if answer is not None:
        return answer
    return _key(provider, base_url, model) not in _UNSUPPORTED


def note_unsupported(
    provider: str | None, base_url: str | None, model: str | None, reason: str = ""
) -> None:
    """Remember that this endpoint rejected a grammar, so later calls skip it."""
    key = _key(provider, base_url, model)
    if key in _UNSUPPORTED:
        return
    _UNSUPPORTED.add(key)
    logger.info(
        "Provider %r does not compile Lark tool grammars; sending unconstrained tools%s",
        key[0] or "openai",
        f" ({reason[:160]})" if reason else "",
    )


def unavailable() -> set[tuple[str, str, str]]:
    """The endpoints learned to be unsupported, for tests and diagnostics."""
    return set(_UNSUPPORTED)


def reset() -> None:
    """Forget every learned answer (tests, or after an endpoint change)."""
    _UNSUPPORTED.clear()
