"""Sign-in for DeepAI Code.

Two flows, both minting the same 36-char API key:

1. Browser sign-in (PKCE + loopback callback): the browser opens
   ``https://api.deepai.org/deepai_code/desktop_auth/`` with ``state``,
   ``port`` and the S256 challenge, the page redirects to
   ``http://127.0.0.1:<port>/auth-callback?code=…&state=…``, and the code is
   exchanged at ``{api_origin}/deepai_code/desktop_auth/exchange/v2/`` (legacy
   ``/exchange/`` on 404).
2. Device code ("Sign in with a code"): ``POST
   {api_origin}/deepai_code/device_auth/`` returns a ``device_code`` and a
   ``XXXX-XXXX`` ``user_code``; the user approves it at
   ``https://api.deepai.org/deepai_code/device/?code=XXXX-XXXX`` and polling
   ``POST {api_origin}/deepai_code/device_auth/token/`` yields the key.

The API origin is ``https://api2.deepai.org`` by default (``api.deepai.org``
with ``T3CODE_DEEPAI_API2=false``), while the browser pages stay pinned to
``api.deepai.org`` — exactly like the CLI.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import math
import re
import secrets
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, ClassVar
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ctx.core.openurl import open_url_detached

from .constants import (
    ACCOUNT_ID_PATTERN,
    ALTERNATE_ORIGIN,
    CONNECT_TOKEN_PATTERN,
    DEVICE_CODE_PATTERN,
    DEVICE_EXPIRY_DEFAULT,
    DEVICE_EXPIRY_MAX,
    DEVICE_INTERVAL_DEFAULT,
    DEVICE_INTERVAL_MAX,
    MODEL_BASE,
    ORIGIN,
    PATH_DEVICE_PAGE,
    PATH_DEVICE_START,
    PATH_DEVICE_TOKEN,
    PATH_EXCHANGE,
    PATH_EXCHANGE_V2,
    PATH_SIGN_IN,
    PKCE_METHOD_PARAM,
    PKCE_METHOD_S256,
    PKCE_PARAM_CHALLENGE,
    PKCE_PARAM_VERIFIER,
    SIGN_IN_ORIGIN,
    USER_CODE_PATTERN,
)
from .credentials import DeepAICredentials, save_deepai_credentials
from .errors import DeepAIHTTPError
from .http import get_origin
from .machine import get_machine_id, get_machine_identity

#: How long to wait for the browser callback (or the device approval) before giving up.
LOGIN_TIMEOUT = 300.0

#: Budget for the code→key exchange / device-auth HTTP request.
EXCHANGE_TIMEOUT = 25.0

#: Retry budget for the idempotent ``v2`` exchange (409 / 5xx / transport).
EXCHANGE_MAX_RETRIES = 2
_EXCHANGE_RETRY_BASE = 0.5
_EXCHANGE_RETRY_CAP = 2.0

_RETRYABLE_STATUS = {409, 500, 502, 503, 504}


@dataclass
class LoginResult:
    """What :func:`login` returns; ``url`` is reused by the CLI to show the link."""

    url: str
    username: str = ""
    is_pro: bool = False
    message: str = "signed in"
    #: The flow opened (or printed) the sign-in URL itself, so the caller must
    #: not open it again — a second visit would start a fresh, unused sign-in.
    handled_browser: bool = False
    method: str = "browser"


@dataclass
class DeviceSignIn:
    """One started device-code sign-in (see :func:`start_device_sign_in`)."""

    device_code: str
    user_code: str
    url: str
    interval_seconds: int = DEVICE_INTERVAL_DEFAULT
    expires_in_seconds: int = DEVICE_EXPIRY_DEFAULT


@dataclass
class DevicePoll:
    """Result of one :func:`poll_device_sign_in` call."""

    state: str  # "pending" | "slow_down" | "approved"
    credentials: dict[str, Any] | None = None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = build_opener(_NoRedirect)


class LoginError(RuntimeError):
    """Sign-in failed in a way the caller should show verbatim."""


# ── PKCE / URL ───────────────────────────────────────────────────────────────


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def new_pkce() -> tuple[str, str]:
    """Return ``(verifier, challenge)`` for S256 PKCE (RFC 7636)."""
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def sign_in_origin() -> str:
    """Origin for the sign-in / device-approval pages.

    Production is pinned to ``api.deepai.org`` even when API requests go
    through ``api2.deepai.org`` (the CLI does the same). Self-hosted / test
    origins are used as-is.
    """
    origin = get_origin()
    if origin in (ORIGIN, ALTERNATE_ORIGIN):
        return SIGN_IN_ORIGIN
    return origin


def sign_in_url(state: str, port: int, challenge: str) -> str:
    """The URL the user's browser opens to start the DeepAI sign-in."""
    params = {"state": state, "port": str(port)}
    if challenge:
        params[PKCE_PARAM_CHALLENGE] = challenge
        params[PKCE_METHOD_PARAM] = PKCE_METHOD_S256
    return f"{sign_in_origin()}{MODEL_BASE}{PATH_SIGN_IN}?{urlencode(params)}"


def device_sign_in_url(user_code: str) -> str:
    """The approval page for a device-code sign-in."""
    return f"{sign_in_origin()}{PATH_DEVICE_PAGE}?{urlencode({'code': user_code})}"


# ── Payload validation / code exchange ───────────────────────────────────────


def _post_json(url: str, payload: dict[str, Any], timeout: float) -> tuple[int, bytes]:
    """POST JSON anonymously; returns ``(status, body)`` (3xx is an error)."""
    body = json.dumps(payload).encode("utf-8")
    req = Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return resp.status, resp.read(1 << 20)
    except HTTPError as exc:
        raw = exc.read(1 << 20)
        if 300 <= exc.code < 400:
            raise LoginError("the sign-in exchange was redirected — try signing in again") from exc
        return exc.code, raw


def _valid_connect_expiry(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _parse_credentials(data: Any) -> dict[str, Any]:
    """Validate a desktop-auth / device-auth credential payload before storing it.

    Mirrors the CLI's ``qJr``: the key must be a non-empty single-line string;
    ``account_id`` is a decimal string without a leading zero; when
    ``legacy_account_ids`` is present it must be a list of 64-char lowercase
    hex ids that includes ``sha256(api_key)``; and ``connect_token`` /
    ``connect_expires_at`` must match the connect-token shape.
    """
    if not isinstance(data, dict):
        raise LoginError("sign-in response was not a JSON object")

    api_key = str(data.get("api_key") or "").strip()
    if not api_key or "\n" in api_key or "\r" in api_key:
        raise LoginError("sign-in response carried no usable API key")

    account_id = data.get("account_id")
    if account_id is not None and not (
        isinstance(account_id, str) and re.fullmatch(ACCOUNT_ID_PATTERN, account_id)
    ):
        raise LoginError("sign-in response carried a malformed account id")

    legacy_ids = data.get("legacy_account_ids")
    if legacy_ids is not None:
        if account_id is None:
            raise LoginError("sign-in response carried legacy account ids without an account id")
        if not isinstance(legacy_ids, list) or not legacy_ids:
            raise LoginError("sign-in response carried empty legacy account ids")
        for item in legacy_ids:
            if not (
                isinstance(item, str)
                and len(item) == 64
                and all(c in "0123456789abcdef" for c in item)
            ):
                raise LoginError("sign-in response carried a malformed legacy account id")
        if hashlib.sha256(api_key.encode()).hexdigest() not in legacy_ids:
            raise LoginError(
                "sign-in response carried legacy account ids that do not match the API key"
            )

    connect_token = data.get("connect_token")
    if connect_token is not None:
        if not isinstance(connect_token, str) or not re.fullmatch(
            CONNECT_TOKEN_PATTERN, connect_token
        ):
            raise LoginError("sign-in response carried a malformed connect token")
        if not _valid_connect_expiry(data.get("connect_expires_at")):
            raise LoginError("sign-in response carried a malformed connect expiry")

    username = data.get("username")
    return {
        "api_key": api_key,
        "username": username if isinstance(username, str) else "",
        "is_pro": bool(data.get("is_pro", False)),
    }


def exchange_code(
    code: str, verifier: str = "", timeout: float = EXCHANGE_TIMEOUT
) -> dict[str, Any]:
    """Turn a one-time sign-in ``code`` into ``{"api_key", "username", ...}``.

    The PKCE ``v2`` endpoint is idempotent, so 409 / 5xx / transport errors are
    retried up to :data:`EXCHANGE_MAX_RETRIES` times; a 404 on the first try
    falls back to the legacy endpoint, whose code is single-use (never retried).
    """
    if not code.strip():
        raise LoginError("the sign-in callback carried no code")
    payload = {"code": code}
    if verifier:
        payload[PKCE_PARAM_VERIFIER] = verifier

    recoverable = bool(verifier)
    origin = get_origin()
    attempt = 0
    while True:
        path = PATH_EXCHANGE_V2 if recoverable else PATH_EXCHANGE
        try:
            status, raw = _post_json(f"{origin}{MODEL_BASE}{path}", payload, timeout)
        except (URLError, TimeoutError) as exc:
            if recoverable and attempt < EXCHANGE_MAX_RETRIES:
                _backoff(attempt)
                attempt += 1
                continue
            raise LoginError(f"could not reach DeepAI to finish sign-in: {exc}") from exc

        if recoverable and attempt == 0 and status == 404:
            recoverable = False
            continue
        if recoverable and attempt < EXCHANGE_MAX_RETRIES and status in _RETRYABLE_STATUS:
            _backoff(attempt)
            attempt += 1
            continue
        break

    if not 200 <= status < 300:
        raise DeepAIHTTPError("sign-in exchange", status, raw)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise LoginError("sign-in response was not valid JSON") from exc
    return _parse_credentials(data)


def _backoff(attempt: int) -> None:
    time.sleep(min(_EXCHANGE_RETRY_CAP, _EXCHANGE_RETRY_BASE * (attempt + 1)))


def _clamped_number(value: Any, default: int, maximum: int) -> int:
    """CLI ``clampNumber``: positive finite numbers are capped, else the default."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        if math.isfinite(number) and number > 0:
            return int(min(number, maximum))
    return default


# ── Device-code sign-in ──────────────────────────────────────────────────────


def start_device_sign_in(timeout: float = EXCHANGE_TIMEOUT) -> DeviceSignIn:
    """Start a device-code sign-in (``POST /deepai_code/device_auth/``)."""
    origin = get_origin()
    status, raw = _post_json(f"{origin}{MODEL_BASE}{PATH_DEVICE_START}", {}, timeout)
    if status == 429:
        raise LoginError("Too many sign-in attempts. Wait a few minutes, then try again.")
    if not 200 <= status < 300:
        raise LoginError("DeepAI could not start sign-in right now. Please try again shortly.")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise LoginError("DeepAI returned an invalid device sign-in response") from exc
    if not isinstance(data, dict):
        raise LoginError("DeepAI returned an invalid device sign-in response")
    device_code = data.get("device_code")
    user_code = data.get("user_code")
    if not isinstance(device_code, str) or not re.fullmatch(DEVICE_CODE_PATTERN, device_code):
        raise LoginError("DeepAI returned an invalid device code")
    if not isinstance(user_code, str) or not re.fullmatch(USER_CODE_PATTERN, user_code):
        raise LoginError("DeepAI returned an invalid user code")
    return DeviceSignIn(
        device_code=device_code,
        user_code=user_code,
        url=device_sign_in_url(user_code),
        interval_seconds=_clamped_number(
            data.get("interval"), DEVICE_INTERVAL_DEFAULT, DEVICE_INTERVAL_MAX
        ),
        expires_in_seconds=_clamped_number(
            data.get("expires_in"), DEVICE_EXPIRY_DEFAULT, DEVICE_EXPIRY_MAX
        ),
    )


def poll_device_sign_in(device_code: str, timeout: float = EXCHANGE_TIMEOUT) -> DevicePoll:
    """Poll one device-code attempt (``POST /deepai_code/device_auth/token/``)."""
    origin = get_origin()
    try:
        status, raw = _post_json(
            f"{origin}{MODEL_BASE}{PATH_DEVICE_TOKEN}", {"device_code": device_code}, timeout
        )
    except (URLError, TimeoutError):
        return DevicePoll("pending")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        data = None
    if 200 <= status < 300:
        return DevicePoll("approved", _parse_credentials(data))
    error = data.get("error") if isinstance(data, dict) else None
    if error == "authorization_pending":
        return DevicePoll("pending")
    if error == "slow_down":
        return DevicePoll("slow_down")
    if error == "access_denied":
        raise LoginError("Sign-in was refused. Start it again to sign in.")
    if error == "expired_token":
        raise LoginError("This sign-in code expired. Start sign-in again.")
    if status >= 500:
        return DevicePoll("pending")
    raise LoginError(f"DeepAI could not finish signing in (HTTP {status})")


def device_login(
    on_user_code: Any | None = None, *, timeout: float = LOGIN_TIMEOUT, open_browser: bool = False
) -> LoginResult:
    """Run a blocking device-code sign-in and store the resulting credentials."""
    flow = start_device_sign_in()
    if open_browser:
        with contextlib.suppress(Exception):
            open_url_detached(flow.url)
    print(f"Open {flow.url} and approve code {flow.user_code}", file=sys.stderr, flush=True)
    if on_user_code is not None:
        with contextlib.suppress(Exception):
            on_user_code(flow)

    deadline = time.monotonic() + timeout
    interval = flow.interval_seconds
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise LoginError(
                "DeepAI sign-in timed out — retry /login deepai, or pass a key directly"
            )
        time.sleep(min(interval, remaining))
        polled = poll_device_sign_in(flow.device_code)
        if polled.state == "approved" and polled.credentials is not None:
            creds = polled.credentials
            _save_credentials(creds)
            return LoginResult(
                url=flow.url,
                username=creds["username"],
                is_pro=creds["is_pro"],
                message=f"signed in as {creds['username']}" if creds["username"] else "signed in",
                handled_browser=True,
                method="device",
            )
        if polled.state == "slow_down":
            interval = min(interval + 5, DEVICE_INTERVAL_MAX)


# ── Loopback callback ────────────────────────────────────────────────────────


class _CallbackHandler(BaseHTTPRequestHandler):
    """Receives ``/auth-callback?code=…&state=…`` from the browser."""

    state: ClassVar[str] = ""
    result: ClassVar[dict[str, Any]] = {}
    done: ClassVar[threading.Event]

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        error = (params.get("error") or [""])[0]
        code = (params.get("code") or [""])[0]
        state = (params.get("state") or [""])[0]
        if parsed.path != "/auth-callback":
            self._reply(404, "Not found", "This page is only used by ctx sign-in.")
            return
        if error:
            self.result["error"] = error
            self._reply(400, "DeepAI sign-in failed", f"{error}. You can close this window.")
            self.done.set()
            return
        if not code:
            self._reply(400, "DeepAI sign-in failed", "The callback carried no code.")
            return
        if not state or not secrets.compare_digest(state, self.state):
            self._reply(400, "DeepAI sign-in failed", "The sign-in state did not match.")
            return
        self.result["code"] = code
        self._reply(200, "DeepAI sign-in complete", "Return to ctx.")
        self.done.set()

    def _reply(self, status: int, title: str, body: str) -> None:
        html = f"<html><body><h2>{title}</h2><p>{body}</p></body></html>".encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html)))
        self.end_headers()
        with contextlib.suppress(OSError):
            self.wfile.write(html)

    def log_message(self, format: str, *args: object) -> None:
        pass


def _bind_callback_server() -> tuple[HTTPServer, threading.Event, dict[str, Any], str]:
    done = threading.Event()
    result: dict[str, Any] = {}
    state = secrets.token_hex(16)
    handler = type(
        "Handler", (_CallbackHandler,), {"done": done, "result": result, "state": state}
    )
    server = HTTPServer(("127.0.0.1", 0), handler)
    return server, done, result, state


# ── Credential storage helper ────────────────────────────────────────────────


def _save_credentials(creds: dict[str, Any]) -> None:
    machine_id, machine_uuid = get_machine_id(), get_machine_identity()[1]
    save_deepai_credentials(
        DeepAICredentials(
            api_key=creds["api_key"],
            username=creds["username"] or None,
            is_pro=creds["is_pro"],
            machine_id=machine_id,
            machine_uuid=machine_uuid,
        )
    )


# ── Browser login ────────────────────────────────────────────────────────────


def login(
    on_auth_url: Any | None = None, *, timeout: float = LOGIN_TIMEOUT, open_browser: bool = True
) -> LoginResult:
    """Run the DeepAI browser sign-in and store the resulting credentials.

    Blocking by design: the CLI runs it in a worker thread. ``on_auth_url`` is
    called with the sign-in URL before waiting, so a caller can display it.
    """
    verifier, challenge = new_pkce()

    server, done, result, state = _bind_callback_server()
    port = int(server.server_address[1])
    url = sign_in_url(state, port, challenge)

    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True
    )
    thread.start()

    opened = False
    if open_browser:
        with contextlib.suppress(Exception):
            opened = open_url_detached(url)
    if not opened:
        # No browser (SSH, headless container): surface the URL so it can be
        # opened elsewhere — the callback still lands on this loopback port.
        print(f"Open this URL to sign in to DeepAI:\n{url}", file=sys.stderr, flush=True)
    if on_auth_url is not None:
        with contextlib.suppress(Exception):
            on_auth_url(url)

    try:
        if not done.wait(timeout):
            raise LoginError(
                "DeepAI sign-in timed out — retry /login deepai, or pass a key directly"
            )
    finally:
        with contextlib.suppress(Exception):
            server.shutdown()
        server.server_close()

    if error := result.get("error"):
        raise LoginError(f"DeepAI sign-in failed: {error}")
    code = result.get("code")
    if not code:
        raise LoginError("DeepAI sign-in finished without an authorization code")

    creds = exchange_code(str(code), verifier)
    _save_credentials(creds)
    return LoginResult(
        url=url,
        username=creds["username"],
        is_pro=creds["is_pro"],
        message=f"signed in as {creds['username']}" if creds["username"] else "signed in",
        handled_browser=True,
        method="browser",
    )
