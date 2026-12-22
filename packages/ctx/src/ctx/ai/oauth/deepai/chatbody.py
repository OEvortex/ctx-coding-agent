"""CLI request-shape helpers for the chat-completions endpoint.

The upstream rejects bodies a DeepAI Code 0.3.61 client would not send
(``400 This request cannot be accepted``). These helpers converge a body onto
the CLI's field set without touching sampling semantics.
"""

from __future__ import annotations

from typing import Any

from .constants import DEFAULT_SYSTEM_PROMPT, DESKTOP_CHAT_KEYS


def _has_system_message(messages: list[Any]) -> bool:
    for msg in messages:
        if isinstance(msg, dict) and msg.get("role") in ("system", "developer"):
            return True
    return False


def ensure_system_message(
    body: dict[str, Any], system_prompt: str = ""
) -> tuple[dict[str, Any], bool]:
    """Insert a default system message when the body has none.

    Unlike :func:`chat_body_fallback` this does **not** touch any other field,
    so it is safe to run preemptively. Returns ``(body, inserted)``.
    """
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        return body, False
    if _has_system_message(messages):
        return body, False
    prompt = system_prompt or DEFAULT_SYSTEM_PROMPT
    new_body = dict(body)
    new_body["messages"] = [{"role": "system", "content": prompt}, *messages]
    return new_body, True


def chat_body_fallback(body: dict[str, Any], system_prompt: str = "") -> dict[str, Any] | None:
    """Converge a chat body to the CLI shape after a 400 shape rejection.

    Keeps only whitelist fields and guarantees a leading system message.
    Returns ``None`` when the body cannot be reshaped (retry is pointless).
    """
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        return None
    prompt = system_prompt or DEFAULT_SYSTEM_PROMPT
    strict = {k: v for k, v in body.items() if k in DESKTOP_CHAT_KEYS}
    if not _has_system_message(messages):
        strict["messages"] = [{"role": "system", "content": prompt}, *messages]
    else:
        strict["messages"] = messages
    return strict
