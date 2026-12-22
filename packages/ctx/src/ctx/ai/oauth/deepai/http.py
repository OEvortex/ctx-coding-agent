"""HTTP transport for the DeepAI Code upstream.

One request shape, mirrored from the 0.3.61 CLI: ``Api-Key`` plus the lane
headers, no redirect following, and 3xx normalized to an auth error.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .constants import (
    ALTERNATE_ORIGIN,
    CODE_AUTH_REQUIRED,
    CODE_NOT_AVAILABLE,
    DESKTOP_INFERENCE_HEADERS,
    ENV_API2_DISABLE,
    ENV_API_ORIGIN,
    HEADER_INSTANCE,
    HEADER_KEY_NAME,
    HEADER_LANE,
    HEADER_MACHINE,
    LANE_VERSION,
    MAX_JSON_BYTES,
    MODEL_BASE,
    ORIGIN,
)
from .credentials import DeepAICredentials
from .errors import DeepAIHTTPError
from .machine import get_machine_id


def get_origin() -> str:
    """Upstream API origin.

    Mirrors the CLI: ``https://api2.deepai.org`` by default, or
    ``https://api.deepai.org`` when ``T3CODE_DEEPAI_API2=false``. ctx's own
    ``DEEPAI_API_ORIGIN`` override wins when it holds an absolute http/https URL.
    """
    raw = os.environ.get(ENV_API_ORIGIN, "").strip().rstrip("/")
    if raw:
        parsed = urlparse(raw)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            return raw
        return ORIGIN
    if os.environ.get(ENV_API2_DISABLE, "").strip().lower() == "false":
        return ALTERNATE_ORIGIN
    return ORIGIN


# ── Process-scoped state ─────────────────────────────────────────────────────

#: Sent as ``X-DeepAI-Code-Instance``. The CLI generates one per process and
#: reuses it for every request; a fresh value per request is a fingerprintable
#: anomaly and defeats the header's purpose.
_INSTANCE_ID = os.urandom(16).hex()

#: Unix timestamp of the last inference request, for the beacon's ``pi`` bit.
_LAST_RELAY_AT: float = 0.0

#: Process start, for the beacon's ``up`` (Node ``process.uptime()``).
_PROCESS_START: float = time.monotonic()

#: Lane chosen by :func:`ctx.ai.oauth.deepai.lane.detect_lane` (None = compiled).
_ACTIVE_LANE: str | None = None


def get_instance_id() -> str:
    """Return this process's instance id."""
    return _INSTANCE_ID


def mark_relay() -> None:
    """Record that an inference request is being sent."""
    global _LAST_RELAY_AT
    _LAST_RELAY_AT = time.time()


def last_relay_at() -> float:
    """When this process last forwarded an inference request (0 = never)."""
    return _LAST_RELAY_AT


def process_start() -> float:
    """``time.monotonic()`` at process start, for the beacon's uptime field."""
    return _PROCESS_START


def active_lane() -> str | None:
    """The lane selected by detection, or ``None`` for the compiled default."""
    return _ACTIVE_LANE


def set_active_lane(lane: str | None) -> None:
    global _ACTIVE_LANE
    _ACTIVE_LANE = lane


# ── Transport ────────────────────────────────────────────────────────────────


class _NoRedirect(HTTPRedirectHandler):
    """Refuse to follow redirects: an invalid key 302s to the login page, and
    following it would disguise an auth failure as a 200 HTML page."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = build_opener(_NoRedirect)


def _request(
    creds: DeepAICredentials,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: float,
    op: str,
    lane_version: str | None = None,
    root_path: bool = False,
) -> tuple[int, bytes]:
    """One upstream JSON request. Returns ``(status, body)`` for any HTTP
    response; raises :class:`DeepAIHTTPError` for 3xx (normalized to 401) and
    lets transport errors (URLError / timeout) propagate.

    ``path`` is relative to ``MODEL_BASE`` unless ``root_path`` is set.
    """
    base = get_origin()
    url = f"{base}{path}" if root_path else f"{base}{MODEL_BASE}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = build_headers(creds, lane_version=lane_version)
    if extra_headers:
        headers.update(extra_headers)
    request = Request(url, data=data, method=method, headers=headers)
    try:
        with _OPENER.open(request, timeout=timeout) as resp:
            return resp.status, resp.read(MAX_JSON_BYTES)
    except HTTPError as exc:
        raw = exc.read(MAX_JSON_BYTES)
        # The country block answers 401 with one plain sentence. The CLI
        # surfaces it as an ``error`` object with code ``not_available``; do the
        # same so callers see the reason instead of an opaque status.
        content_type = (exc.headers.get("Content-Type") or "") if exc.headers else ""
        if exc.code == 401 and content_type.startswith("text/plain"):
            message = raw.decode("utf-8", "replace").strip()
            return 401, json.dumps(
                {
                    "error": {
                        "type": CODE_NOT_AVAILABLE,
                        "code": CODE_NOT_AVAILABLE,
                        "message": message,
                    }
                }
            ).encode()
        if 300 <= exc.code < 400:
            # 3xx means the key is invalid; surface a recognizable
            # auth_required 401 instead of a bare redirect.
            synthetic = json.dumps(
                {
                    "error": {
                        "type": CODE_AUTH_REQUIRED,
                        "code": CODE_AUTH_REQUIRED,
                        "message": (
                            "upstream redirected to the login page "
                            f"(API key invalid or expired, status={exc.code})"
                        ),
                    }
                }
            ).encode()
            raise DeepAIHTTPError(op, 401, synthetic) from exc
        return exc.code, raw


def _request_json(
    creds: DeepAICredentials,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    timeout: float,
    op: str,
    lane_version: str | None = None,
    root_path: bool = False,
) -> Any:
    """Like :func:`_request` but parses the JSON body and raises on non-2xx."""
    status, raw = _request(
        creds,
        method,
        path,
        body=body,
        timeout=timeout,
        op=op,
        lane_version=lane_version,
        root_path=root_path,
    )
    if not 200 <= status < 300:
        raise DeepAIHTTPError(op, status, raw)
    try:
        return json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise DeepAIHTTPError(op, status, raw) from exc


# ── Headers builder ──────────────────────────────────────────────────────────


def build_headers(
    creds: DeepAICredentials, lane_version: str | None = None, instance_id: str | None = None
) -> dict[str, str]:
    """Build the headers for a DeepAI Code inference request.

    Mirrors the CLI, which sends ``Api-Key`` plus the lane headers on every
    JSON request and lets Node's ``fetch`` supply the User-Agent family.

    - ``X-DeepAI-Code-Machine`` is sha256 of the OS machine id (recomputed from
      the OS, never a stored random value) and is omitted when unreadable.
    - ``X-DeepAI-Code-Instance`` is process-scoped, not per request.
    - ``X-DeepAI-Code-Check-In`` / ``-Beacon`` / ``-Proof`` are **not** sent here:
      the CLI only attaches them to ``/theos`` (see
      :func:`build_theos_headers`) or to model calls via
      :func:`build_call_proof`.
    """
    lane = lane_version or active_lane() or LANE_VERSION
    machine_fp = creds.machine_id or get_machine_id()

    headers: dict[str, str] = {
        "Content-Type": "application/json",
        HEADER_KEY_NAME: creds.api_key,
        HEADER_LANE: lane,
        HEADER_INSTANCE: instance_id or get_instance_id(),
        **DESKTOP_INFERENCE_HEADERS,
    }
    if machine_fp:
        headers[HEADER_MACHINE] = machine_fp
    return headers
