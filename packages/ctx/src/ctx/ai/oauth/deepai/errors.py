"""Upstream error taxonomy for DeepAI Code (CLI 0.3.61 wire shape)."""

from __future__ import annotations

import contextlib
import json
import time
from datetime import datetime
from typing import Any

from .constants import (
    CODE_AUTH_REQUIRED,
    CODE_CHECK_IN_REFUSED,
    CODE_EMAIL_UNVERIFIED,
    CODE_INVALID_API_KEY,
    CODE_INVALID_REQ,
    CODE_LANE_UNSUPPORTED,
    CODE_MACHINE_BOUND,
    CODE_MACHINE_REQUIRED,
    CODE_NETWORK_BOUND,
    CODE_NOT_ACCEPTED_MSG,
    CODE_NOT_DEEPAI_CODE_MSG,
    CODE_PRO_REQUIRED,
    CODE_RATE_LIMIT,
    CODE_SESSION_BUSY,
    CODE_SOCIAL_LOGIN,
    CODE_THEOS_EXHAUSTED,
    CODE_THEOS_INSUFFICIENT,
)


class DeepAIHTTPError(Exception):
    """A non-2xx response from the DeepAI upstream.

    Failures use ``{"error": {"message", "type", "code"}}``; the classifiers
    tell terminal states (wrong lane, blocked account, exhausted quota) from
    retryable ones (capacity, rate limit, 5xx).
    """

    def __init__(self, op: str, status: int, body: bytes | str = b"") -> None:
        self.op = op
        self.status = status
        self.body = body.encode("utf-8", "replace") if isinstance(body, str) else (body or b"")
        super().__init__(self._render())

    def _payload(self) -> dict[str, Any]:
        try:
            data = json.loads(self.body.decode("utf-8", "replace"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    @property
    def error_obj(self) -> dict[str, Any]:
        err = self._payload().get("error")
        return err if isinstance(err, dict) else {}

    @property
    def code(self) -> str:
        return str(self.error_obj.get("code") or "")

    @property
    def message(self) -> str:
        return str(self.error_obj.get("message") or "")

    def _render(self) -> str:
        msg = self.message
        if not msg:
            text = self.body.decode("utf-8", "replace").strip()
            msg = text[:200] + ("…" if len(text) > 200 else "")
        if msg:
            return f"{self.op}: HTTP {self.status}: {msg}"
        return f"{self.op}: HTTP {self.status}"

    @property
    def retryable(self) -> bool:
        """Worth retrying / failing over: capacity, rate limit, auth, 5xx."""
        if self.code in (
            CODE_SOCIAL_LOGIN,
            CODE_MACHINE_REQUIRED,
            CODE_MACHINE_BOUND,
            CODE_NETWORK_BOUND,
            CODE_PRO_REQUIRED,
            CODE_LANE_UNSUPPORTED,
            CODE_THEOS_EXHAUSTED,
            CODE_THEOS_INSUFFICIENT,
            CODE_CHECK_IN_REFUSED,
        ):
            return False
        if self.code == CODE_RATE_LIMIT or self.status in (
            401,
            403,
            408,
            409,
            429,
            500,
            502,
            503,
            504,
        ):
            return True
        return self.status >= 500

    @property
    def auth_failed(self) -> bool:
        if self.status == 401:
            return True
        return self.code in (CODE_AUTH_REQUIRED, CODE_INVALID_API_KEY, CODE_EMAIL_UNVERIFIED)

    @property
    def social_login_required(self) -> bool:
        return self.code == CODE_SOCIAL_LOGIN

    @property
    def machine_required(self) -> bool:
        return self.code in (CODE_MACHINE_REQUIRED, CODE_MACHINE_BOUND, CODE_NETWORK_BOUND)

    @property
    def pro_required(self) -> bool:
        return self.code == CODE_PRO_REQUIRED

    @property
    def email_unverified(self) -> bool:
        return self.code == CODE_EMAIL_UNVERIFIED

    @property
    def lane_unsupported(self) -> bool:
        return self.status == 426 or self.code == CODE_LANE_UNSUPPORTED

    @property
    def body_rejected(self) -> bool:
        """Upstream rejected the request shape (not a DeepAI Code body)."""
        if self.status != 400:
            return False
        lowered = self.body.decode("utf-8", "replace").lower()
        if CODE_NOT_DEEPAI_CODE_MSG in lowered or CODE_NOT_ACCEPTED_MSG in lowered:
            return True
        return self.code == CODE_INVALID_REQ

    @property
    def quota_exhausted(self) -> bool:
        return self.code in (CODE_THEOS_EXHAUSTED, CODE_THEOS_INSUFFICIENT)

    @property
    def check_in_refused(self) -> bool:
        return self.code == CODE_CHECK_IN_REFUSED

    @property
    def capacity_waiting(self) -> bool:
        return self.status == 409 and self.code == CODE_SESSION_BUSY

    def quota_reset_at(self, fallback_seconds: float = 6 * 3600) -> float:
        """Epoch time when a quota exhaustion resets (``refresh_at`` or fallback)."""
        raw = str(self.error_obj.get("refresh_at") or "")
        if raw:
            with contextlib.suppress(ValueError, OverflowError):
                ts = datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
                if ts > time.time():
                    return ts
        return time.time() + fallback_seconds
