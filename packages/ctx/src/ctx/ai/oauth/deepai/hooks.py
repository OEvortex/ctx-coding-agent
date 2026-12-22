"""SDK hooks: lane headers on every request, ``409 session_busy`` retry delay.

Injects the DeepAI lane headers into every OpenAI SDK request, replacing the
default ``Authorization: Bearer`` with ``Api-Key`` and completing the
``/theos`` check-in first. Matches the CLI 0.3.61 wire protocol.
"""

from __future__ import annotations

import asyncio
from typing import Any

from .checkin import ensure_check_in, needs_check_in
from .constants import CODE_SESSION_BUSY, HEADER_PROOF
from .credentials import load_deepai_credentials
from .http import build_headers, mark_relay
from .proof import build_call_proof


def _deepai_retry_delay(info: dict[str, Any], context: dict[str, Any]) -> float | None:
    """``before_provider_retry`` listener: honor ``409 session_busy``.

    The upstream rejects with ``session_busy`` + ``Retry-After`` when the
    account's coding capacity is in use. Only DeepAI requests get the delay.
    """
    if context.get("provider", "").lower() != "deepai":
        return None
    if int(info.get("status") or 0) != 409:
        return None
    body = str(info.get("body") or "")
    if CODE_SESSION_BUSY not in body:
        return None
    headers = info.get("headers")
    raw: Any = None
    get = getattr(headers, "get", None)
    if get is not None:
        raw = get("Retry-After") or get("retry-after")
    elif isinstance(headers, dict):
        raw = headers.get("Retry-After") or headers.get("retry-after")
    if raw is None or str(raw).strip() == "":
        return 2.0
    try:
        secs = int(str(raw).strip())
    except (TypeError, ValueError):
        return 2.0
    return float(min(max(secs, 1), 30))


def register_deepai_headers_listener() -> None:
    """Register the DeepAI provider hooks (headers + capacity retry)."""
    from ctx.ai.provider_hooks import register_error_listener, register_headers_listener

    @register_error_listener
    def _deepai_error_listener(info: dict[str, Any], context: dict[str, Any]) -> float | None:
        return _deepai_retry_delay(info, context)

    @register_headers_listener
    async def _deepai_headers(headers: dict[str, str | None], context: dict[str, Any]) -> None:
        if context.get("provider", "").lower() != "deepai":
            return
        creds = load_deepai_credentials()
        if creds is None:
            return
        # The check-in is cadence-gated and failure-tolerant. Test the gate
        # first so the common path never pays a thread hop or a /theos call.
        if needs_check_in(creds):
            await asyncio.to_thread(ensure_check_in, creds)
        h = build_headers(creds)
        payload = context.get("payload")
        if isinstance(payload, dict):
            proof = build_call_proof(creds, payload)
            if proof:
                h[HEADER_PROOF] = proof
        # DeepAI uses Api-Key rather than the default Authorization bearer.
        headers["Authorization"] = None  # type: ignore[index]
        headers.update(h)  # type: ignore[arg-type]
        mark_relay()
