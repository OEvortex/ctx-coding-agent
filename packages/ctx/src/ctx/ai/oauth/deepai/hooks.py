"""SDK hooks: lane headers on every request, ``409 session_busy`` retry delay.

Injects the DeepAI lane headers into every OpenAI SDK request, replacing the
default ``Authorization: Bearer`` with ``Api-Key`` and completing the ``/theos``
check-in first. Nothing here depends on a DeepAI Code installation.
"""

from __future__ import annotations

import asyncio
from typing import Any

from .checkin import ensure_check_in, needs_check_in
from .constants import CODE_SESSION_BUSY
from .credentials import load_deepai_credentials
from .http import build_headers, mark_relay
from .proof import build_call_proof


def _deepai_retry_delay(info: dict[str, Any], context: dict[str, Any]) -> float | None:
    """``before_provider_retry`` listener: honor ``409 session_busy``.

    The upstream rejects with ``session_busy`` + ``Retry-After`` when the
    account's coding capacity is in use (the Go gateway waits it out and
    retries). Only DeepAI requests get the delay; everything else returns
    ``None`` and the transport raises as usual.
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
        return 2.0  # Go fallback when the header is absent
    try:
        secs = int(str(raw).strip())
    except (TypeError, ValueError):
        return 2.0
    return float(min(max(secs, 1), 30))


def register_deepai_headers_listener() -> None:
    """Register the DeepAI provider hooks (headers + capacity retry).

    Call once at import time so every SDK request for the ``deepai`` provider
    carries the correct lane protocol headers — and completes the /theos
    check-in first (cadence-gated, off the event loop, never fatal). The error
    listener honors ``409 session_busy`` by asking the transport to wait
    ``Retry-After`` and retry.
    """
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
        # The check-in is what moves the account from the substitute model
        # branch to the real one; it is cadence-gated and failure-tolerant.
        # Test the gate first: paying a thread hop (and any /theos round trip)
        # on every request made the fast path as slow as the rare one.
        if needs_check_in(creds):
            await asyncio.to_thread(ensure_check_in, creds)
        h = build_headers(creds)
        # Model calls carry a tag over the exact body sent, signed with the
        # nonce of the last check-in (desktop ``callProof``). In the default
        # "off" mode this is a no-op; it is pure hashing otherwise, so it runs
        # inline instead of through the thread pool.
        payload = context.get("payload")
        if isinstance(payload, dict):
            proof = build_call_proof(creds, payload)
            if proof:
                h["X-DeepAI-Code-Proof"] = proof
        # Remove the default "Authorization: Bearer" header — DeepAI uses Api-Key
        headers["Authorization"] = None  # type: ignore[index]
        headers.update(h)  # type: ignore[arg-type]
        # The beacon's ``pi`` bit reports whether this process relayed inference
        # inside the check-in window, so this is where that fact is recorded.
        mark_relay()
