"""``X-DeepAI-Code-Proof`` generation — in-process only, no CLI helper.

The installed CLI signs check-ins and model calls with a bundled
``t3-resource-monitor --attest`` helper holding that build's signing key. This
client never executes or reads anything from the CLI install, so the header is
produced in one of two explicit modes (``DEEPAI_PROOF``):

``off`` (default)
    Omit the header. The upstream answers 200 without it (measured 2026-12),
    and the CLI itself omits the header whenever its helper is unavailable.

``random``
    Emit a protocol-shaped 32-hex value. This claims "protocol-compatible",
    never that the request is attested by a real client build.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from typing import Any

from .constants import APP_VERSION, PROOF_ENV, PROOF_OFF, PROOF_RANDOM
from .credentials import DeepAICredentials
from .http import get_instance_id
from .machine import get_machine_id

logger = logging.getLogger(__name__)

_WARNED_MODES: set[str] = set()


def proof_mode() -> str:
    """The configured proof mode; anything unrecognised degrades to ``off``."""
    raw = os.environ.get(PROOF_ENV, "").strip().lower()
    if raw in ("", PROOF_OFF):
        return PROOF_OFF
    if raw == PROOF_RANDOM:
        return PROOF_RANDOM
    if raw not in _WARNED_MODES:
        _WARNED_MODES.add(raw)
        logger.warning(
            "%s=%s is not supported (the CLI attest helper is never used); falling back to %s",
            PROOF_ENV,
            raw,
            PROOF_OFF,
        )
    return PROOF_OFF


def _proof_value(_request: dict[str, Any]) -> str:
    if proof_mode() == PROOF_RANDOM:
        return os.urandom(16).hex()
    return ""


def _account_id(api_key: str) -> str:
    """``sha256`` of the API key, hex (the CLI's account id)."""
    return hashlib.sha256(api_key.encode()).hexdigest()


def check_in_proof_request(creds: DeepAICredentials, nonce: str | None = None) -> dict[str, Any]:
    """The proof payload for ``/theos``: ``{n, a, m, i, v}``."""
    return {
        "n": nonce or "",
        "a": _account_id(creds.api_key),
        "m": creds.machine_id or get_machine_id(),
        "i": get_instance_id(),
        "v": APP_VERSION,
    }


def call_proof_request(nonce: str, body: bytes) -> dict[str, Any]:
    """The tag payload for a model call: ``{n, b}``."""
    return {"n": nonce, "b": hashlib.sha256(body).hexdigest()}


def build_check_in_proof(creds: DeepAICredentials, nonce: str | None = None) -> str:
    """``X-DeepAI-Code-Proof`` for a ``/theos`` request."""
    return _proof_value(check_in_proof_request(creds, nonce))


def build_call_proof(creds: DeepAICredentials, payload: dict[str, Any]) -> str:
    """``X-DeepAI-Code-Proof`` for a model call, or ``""`` before any check-in."""
    if proof_mode() != PROOF_RANDOM:
        return ""

    from .checkin import current_nonce

    nonce = current_nonce(creds)
    if not nonce:
        return ""
    body = json.dumps(payload).encode("utf-8")
    return _proof_value(call_proof_request(nonce, body))
