"""The ``/theos`` check-in channel and quota probes.

``/theos`` is the check-in channel: success *and* refusal bodies carry the next
``check_in`` challenge. Only a returned nonce earns the real model branch — an
unchecked-in client is served a substitute — so inference is gated on
:func:`ensure_check_in`.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from dataclasses import dataclass

from .constants import (
    APP_VERSION,
    DEFAULT_CHECK_IN_BUDGET,
    HEADER_BEACON,
    HEADER_CHECK_IN,
    HEADER_PROOF,
    LANE_VERSION,
    PATH_THEOS,
    THEOS_TIMEOUT,
)
from .credentials import DeepAICredentials
from .errors import DeepAIHTTPError
from .http import _request, build_headers, last_relay_at, process_start
from .lane import note_upstream_lane
from .proof import build_check_in_proof

#: Window in which a server that answered /theos without a check-in is treated
#: as a legacy server.
CHECK_IN_MIN_INTERVAL = 30.0

#: Retry delay after a transient check-in failure while the previous challenge
#: is still fresh.
CHECK_IN_RETRY_INTERVAL = 5.0

#: Silent lock after ``check_in_refused`` when the refusal carries no new
#: challenge. Retained for the legacy helper API; the desktop does not lock.
CHECK_IN_REFUSED_LOCK = 6 * 3600.0


@dataclass
class CheckIn:
    """The ``check_in:{nonce, seconds}`` challenge from a ``/theos`` response."""

    nonce: str = ""
    seconds: int = 0

    @property
    def valid(self) -> bool:
        """Nonce is 32 lowercase hex chars and seconds is positive."""
        if self.seconds <= 0 or len(self.nonce) != 32:
            return False
        return all(c in "0123456789abcdef" for c in self.nonce)


@dataclass
class CheckInOutcome:
    """Result of one :func:`ensure_check_in` call (for logs / metrics)."""

    attempted: bool = False
    waited: float = 0.0
    timed_out: bool = False
    err: Exception | None = None


@dataclass
class _CheckInState:
    """Per-account check-in state (keyed by API key, like the desktop)."""

    check_in: CheckIn | None = None
    noted_at: float = 0.0  # when the challenge was captured
    sent_at: float = 0.0  # when the /theos that produced it was sent
    attempt_at: float = 0.0  # last proactive check-in attempt
    retry_at: float = 0.0  # earliest retry after a transient failure
    legacy_at: float = 0.0  # last /theos answer without a challenge (current lane)
    acked_nonce: str = ""  # nonce already echoed back to upstream (legacy view)
    acked_at: float = 0.0
    refused_until: float = 0.0  # check_in_refused silent lock expiry


_CHECK_IN_STORE: dict[str, _CheckInState] = {}


def _check_in_state(api_key: str) -> _CheckInState:
    return _CHECK_IN_STORE.setdefault(api_key, _CheckInState())


def current_nonce(creds: DeepAICredentials) -> str:
    """The nonce this account should present (per-object override wins)."""
    if creds.check_in_nonce:
        return creds.check_in_nonce
    st = _CHECK_IN_STORE.get(creds.api_key)
    return st.check_in.nonce if st and st.check_in else ""


def _mark_check_in_acked(api_key: str, nonce: str) -> None:
    """Record that ``nonce`` was echoed back (legacy per-credentials view)."""
    if not nonce:
        return
    st = _check_in_state(api_key)
    st.acked_nonce = nonce
    st.acked_at = time.time()


def _captured_check_in(body: bytes | str) -> CheckIn | None:
    """The valid ``check_in`` challenge in a /theos body, or ``None``."""
    try:
        payload = json.loads(body if isinstance(body, str) else body.decode("utf-8", "replace"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    raw = payload.get("check_in")
    if not isinstance(raw, dict):
        return None
    try:
        ci = CheckIn(nonce=str(raw.get("nonce") or ""), seconds=int(raw.get("seconds") or 0))
    except (TypeError, ValueError):
        return None
    return ci if ci.valid else None


def _lock_check_in(api_key: str) -> None:
    st = _check_in_state(api_key)
    st.refused_until = time.time() + CHECK_IN_REFUSED_LOCK


def _check_in_budget() -> float:
    raw = os.environ.get("DEEPAI_CHECKIN_BUDGET", "").strip()
    if not raw:
        return DEFAULT_CHECK_IN_BUDGET
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_CHECK_IN_BUDGET
    return value if value > 0 else DEFAULT_CHECK_IN_BUDGET


def _is_timeout(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    reason = getattr(exc, "reason", None)
    return isinstance(reason, (TimeoutError,)) or "timed out" in str(exc).lower()


@dataclass
class Allowance:
    """``/theos`` quota payload (``balance`` / ``granted`` are strings)."""

    enabled: bool = False
    balance: str = ""
    granted: str = ""
    refresh_at: str = ""
    lane_version: int = 0
    check_in: CheckIn | None = None

    @classmethod
    def from_json(cls, raw: bytes) -> Allowance:
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return cls()
        if not isinstance(data, dict):
            return cls()
        ci_raw = data.get("check_in")
        ci = None
        if isinstance(ci_raw, dict):
            ci = CheckIn(
                nonce=str(ci_raw.get("nonce") or ""), seconds=int(ci_raw.get("seconds") or 0)
            )
        try:
            lane = int(data.get("lane_version") or 0)
        except (TypeError, ValueError):
            lane = 0
        return cls(
            enabled=bool(data.get("enabled", False)),
            balance=str(data.get("balance") or ""),
            granted=str(data.get("granted") or ""),
            refresh_at=str(data.get("refresh_at") or ""),
            lane_version=lane,
            check_in=ci,
        )


def theos(creds: DeepAICredentials, timeout: float = THEOS_TIMEOUT) -> Allowance:
    """Query the account's free quota / balance — and run the check-in handshake.

    ``/theos`` is the check-in channel: success *and* refusal bodies carry the
    next ``check_in`` challenge. The cadence is anchored to when this request
    was *sent* (desktop ``lastCheckInAt = sentAt``), not to a client-side ack.
    A 2xx without a fresh challenge on the current lane marks a legacy server
    for 30s so the client does not re-check-in in a loop.
    """
    st = _check_in_state(creds.api_key)
    # The nonce we are about to echo (per-object override wins, then the store).
    sent_nonce = current_nonce(creds)
    headers = build_theos_headers(creds, nonce=sent_nonce)
    sent_at = time.time()

    status, raw = _request(
        creds, "GET", PATH_THEOS, extra_headers=headers, timeout=timeout, op="theos"
    )
    _mark_check_in_acked(creds.api_key, sent_nonce)
    fresh = _captured_check_in(raw)
    if fresh is not None:
        st.check_in = fresh
        st.noted_at = time.time()
        st.sent_at = sent_at
    else:
        payload: dict[str, object] = {}
        with contextlib.suppress(json.JSONDecodeError, UnicodeDecodeError):
            loaded = json.loads(raw.decode("utf-8", "replace"))
            if isinstance(loaded, dict):
                payload = loaded
        enabled = payload.get("enabled")
        lane_raw = payload.get("lane_version")
        lane_number: int | None = None
        if isinstance(lane_raw, (int, float, str)):
            try:
                lane_number = int(lane_raw)
            except (TypeError, ValueError):
                lane_number = None
        if enabled is False or lane_number is None or lane_number < int(LANE_VERSION):
            st.legacy_at = sent_at

    if not 200 <= status < 300:
        err = DeepAIHTTPError("theos", status, raw)
        if err.check_in_refused and fresh is None:
            _lock_check_in(creds.api_key)
        raise err
    allowance = Allowance.from_json(raw)
    note_upstream_lane(allowance.lane_version)
    return allowance


def _check_in_due(st: _CheckInState, now: float) -> bool:
    """Desktop cadence: half-life, transient retry window, legacy window."""
    if st.legacy_at and now - st.legacy_at < CHECK_IN_MIN_INTERVAL:
        return False
    ci = st.check_in
    if ci is not None and ci.valid and st.sent_at:
        age = now - st.sent_at
        if age < ci.seconds / 2:
            return False
        if age < ci.seconds and now < st.retry_at:
            return False
    return True


def ensure_check_in(creds: DeepAICredentials, budget: float | None = None) -> CheckInOutcome:
    """Complete the check-in before inference (desktop ``ensureCheckedIn``).

    Cadence mirrors the installed app:

    - after a challenge, re-check-in at ``seconds/2`` measured from when the
      /theos request that produced it was *sent*;
    - while the challenge is still fresh, a transient failure (5xx) is
      retried after 5s instead of surfacing;
    - a 2xx without a challenge on the current lane marks a legacy server for
      30s (no re-check-in loop);
    - failures are returned in :class:`CheckInOutcome` rather than raised, so
      the caller keeps its existing contract.
    """
    out = CheckInOutcome()
    if creds is None or not creds.api_key:
        return out
    st = _check_in_state(creds.api_key)
    now = time.time()
    if st.refused_until and now < st.refused_until:
        return out
    if not _check_in_due(st, now):
        return out
    st.attempt_at = now

    out.attempted = True
    start = time.time()
    try:
        theos(creds, timeout=budget if budget and budget > 0 else _check_in_budget())
    except Exception as exc:  # noqa: BLE001
        out.err = exc
        out.timed_out = _is_timeout(exc)
        # The previous challenge is still usable: a server error, or a refusal
        # that carries a fresh challenge, is context — not admission failure.
        ci = st.check_in
        valid_mark = ci is not None and ci.valid and st.sent_at and now - st.sent_at < ci.seconds
        renewable = isinstance(exc, DeepAIHTTPError) and _captured_check_in(exc.body) is not None
        if valid_mark and (not isinstance(exc, DeepAIHTTPError) or exc.status >= 500 or renewable):
            if not isinstance(exc, DeepAIHTTPError) or exc.status >= 500:
                st.retry_at = time.time() + CHECK_IN_RETRY_INTERVAL
            out.err = None
    out.waited = time.time() - start
    return out


# ── Check-in helpers (legacy per-credentials view) ───────────────────────────
#
# These operate on the per-key store but keep the ``DeepAICredentials`` fields
# in sync so one-shot callers (and tests) can drive the state by hand.


def _sync_creds_check_in(creds: DeepAICredentials) -> None:
    st = _CHECK_IN_STORE.get(creds.api_key)
    if st is None or st.check_in is None:
        return
    creds.check_in_nonce = st.check_in.nonce
    creds.check_in_seconds = st.check_in.seconds
    creds.check_in_noted_at = st.noted_at
    creds.check_in_acked_at = st.acked_at
    creds.check_in_refused_until = st.refused_until


def needs_check_in(creds: DeepAICredentials) -> bool:
    """True when the account should attempt a check-in now (desktop cadence)."""
    st = _check_in_state(creds.api_key)
    now = time.time()
    if st.refused_until and now < st.refused_until:
        return False
    return _check_in_due(st, now)


def is_check_in_locked(creds: DeepAICredentials) -> bool:
    """True while the account sits under the ``check_in_refused`` silent lock."""
    st = _CHECK_IN_STORE.get(creds.api_key)
    return bool(st and st.refused_until and time.time() < st.refused_until)


def acknowledge_check_in(creds: DeepAICredentials, nonce: str, seconds: int) -> None:
    """Record a successful check-in response (challenge + send anchor)."""
    st = _check_in_state(creds.api_key)
    st.check_in = CheckIn(nonce=nonce, seconds=max(int(seconds), int(CHECK_IN_MIN_INTERVAL)))
    st.noted_at = time.time()
    st.sent_at = st.noted_at
    _mark_check_in_acked(creds.api_key, nonce)
    _sync_creds_check_in(creds)


def lock_check_in(creds: DeepAICredentials) -> None:
    """Lock check-in after a refusal (6-hour cooldown)."""
    _lock_check_in(creds.api_key)
    creds.check_in_refused_until = time.time() + CHECK_IN_REFUSED_LOCK


def build_theos_headers(
    creds: DeepAICredentials,
    lane_version: str | None = None,
    instance_id: str | None = None,
    nonce: str | None = None,
) -> dict[str, str]:
    """Build headers for a /theos request (check-in nonce, beacon, proof).

    The beacon is ``v=<version>;up=<uptime>;pi=<0|1>``, where ``up`` is process
    uptime (the desktop's ``process.uptime()``) and ``pi`` reports whether this
    process forwarded an inference request within the current check-in window
    (``seconds``, default 600). ``focus`` is omitted: the CLI has no window
    focus to report, and the desktop leaves unknown facts out too.
    """
    headers = build_headers(creds, lane_version, instance_id)

    st = _CHECK_IN_STORE.get(creds.api_key)
    store_ci = st.check_in if st else None
    presented = nonce if nonce is not None else creds.check_in_nonce
    if presented is None:
        presented = store_ci.nonce if store_ci else ""
    if presented:
        headers[HEADER_CHECK_IN] = presented

    seconds = creds.check_in_seconds
    if store_ci is not None and store_ci.seconds > 0:
        seconds = store_ci.seconds
    window = seconds if seconds > 0 else 600
    uptime = max(int(time.monotonic() - process_start()), 0)
    relay = last_relay_at()
    pi = 1 if relay and time.time() - relay < window else 0
    headers[HEADER_BEACON] = f"v={APP_VERSION};up={uptime};pi={pi}"

    proof = build_check_in_proof(creds, presented)
    if proof:
        headers[HEADER_PROOF] = proof

    return headers


__all__ = [
    "CHECK_IN_MIN_INTERVAL",
    "CHECK_IN_REFUSED_LOCK",
    "CHECK_IN_RETRY_INTERVAL",
    "Allowance",
    "CheckIn",
    "CheckInOutcome",
    "acknowledge_check_in",
    "build_theos_headers",
    "current_nonce",
    "ensure_check_in",
    "is_check_in_locked",
    "lock_check_in",
    "needs_check_in",
    "theos",
]
