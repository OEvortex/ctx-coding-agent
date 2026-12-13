"""Browser sign-in for DeepAI Code (PKCE + loopback callback).

Same wire flow the desktop app and the Go gateway use:

1. open ``{origin}/deepai_code/desktop_auth/`` with ``state``, ``port`` and the
   S256 PKCE challenge — the upstream page authenticates the user (Google,
   Apple, email+password) and redirects back to
   ``http://127.0.0.1:<port>/auth-callback?code=…&state=…``;
2. exchange the one-time ``code`` at ``/desktop_auth/exchange/v2/`` with the
   PKCE verifier (falling back to the legacy ``/desktop_auth/exchange/`` on
   404) and store the returned API key.

No DeepAI Code installation is involved: the browser does the sign-in and this
module talks plain HTTPS.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import secrets
import sys
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, ClassVar
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ctx.core.openurl import open_url_detached

from .constants import (
    ALTERNATE_ORIGIN,
    MODEL_BASE,
    ORIGIN,
    PATH_EXCHANGE,
    PATH_EXCHANGE_V2,
    PATH_SIGN_IN,
    PKCE_METHOD_PARAM,
    PKCE_METHOD_S256,
    PKCE_PARAM_CHALLENGE,
    PKCE_PARAM_VERIFIER,
)
from .credentials import DeepAICredentials, save_deepai_credentials
from .errors import DeepAIHTTPError
from .http import get_origin
from .machine import get_machine_id, get_machine_identity

#: How long to wait for the browser callback before giving up.
LOGIN_TIMEOUT = 300.0

#: Budget for the code→key exchange request.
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
    """Origin for the sign-in page.

    Production is pinned to ``api.deepai.org`` even when requests go through
    ``api2.deepai.org`` (the app does the same, so OAuth never lands on api2).
    Self-hosted / test origins are used as-is.
    """
    origin = get_origin()
    if origin in (ORIGIN, ALTERNATE_ORIGIN):
        return ORIGIN
    return origin


def sign_in_url(state: str, port: int, challenge: str) -> str:
    """The URL the user's browser opens to start the DeepAI sign-in."""
    params = {"state": state, "port": str(port)}
    if challenge:
        params[PKCE_PARAM_CHALLENGE] = challenge
        params[PKCE_METHOD_PARAM] = PKCE_METHOD_S256
    return f"{sign_in_origin()}{MODEL_BASE}{PATH_SIGN_IN}?{urlencode(params)}"


# ── Code exchange ────────────────────────────────────────────────────────────


def _post_json(url: str, payload: dict[str, str], timeout: float) -> tuple[int, bytes]:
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


def _validate_identity(account_id: Any, legacy_ids: Any) -> None:
    """Reject a malformed exchange response before storing its key.

    ``account_id`` must be a decimal string (no leading zero, ≤20 digits) and
    ``legacy_account_ids`` — when present — a list of 64-char lowercase hex ids
    only alongside an ``account_id``.
    """
    if account_id is not None and not (
        isinstance(account_id, str) and account_id.isdigit() and account_id[0] != "0"
    ):
        raise LoginError("sign-in response carried a malformed account id")
    if legacy_ids is None:
        return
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
    if not isinstance(data, dict):
        raise LoginError("sign-in response was not a JSON object")
    api_key = str(data.get("api_key") or "").strip()
    if not api_key or "\n" in api_key or "\r" in api_key:
        raise LoginError("sign-in response carried no usable API key")
    _validate_identity(data.get("account_id"), data.get("legacy_account_ids"))
    return {
        "api_key": api_key,
        "username": str(data.get("username") or ""),
        "is_pro": bool(data.get("is_pro", False)),
    }


def _backoff(attempt: int) -> None:
    time.sleep(min(_EXCHANGE_RETRY_CAP, _EXCHANGE_RETRY_BASE * (attempt + 1)))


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


# ── Login ────────────────────────────────────────────────────────────────────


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
    return LoginResult(
        url=url,
        username=creds["username"],
        is_pro=creds["is_pro"],
        message=f"signed in as {creds['username']}" if creds["username"] else "signed in",
        handled_browser=True,
    )
