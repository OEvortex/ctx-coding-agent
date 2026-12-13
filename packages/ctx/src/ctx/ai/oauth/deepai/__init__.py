"""DeepAI Code (deepai.org) provider — standalone wire-protocol client.

This package mirrors the Go reference implementation in
``~/DeepAICode2API/internal/deepai``. It talks plain HTTPS to the upstream and
**never** reads, executes, or imports anything from a DeepAI Code desktop
installation:

- credentials come from ``DEEPAI_API_KEY`` or the CTX cache
  (``~/.ctx/deepai_auth.json``) — there is no desktop-secret import;
- every JSON request carries ``Api-Key`` plus the lane headers
  (``X-DeepAI-Code-Theos`` / ``-Instance`` / ``-Machine``) and the Node-fetch
  header family (``User-Agent: node`` …);
- ``/theos`` is the check-in channel: it hands out a nonce on success *and*
  refusal, the next call echoes it back with ``X-DeepAI-Code-Check-In`` plus a
  ``X-DeepAI-Code-Beacon`` heartbeat, and only a completed check-in earns the
  real model branch (an unchecked-in client falls onto the substitute branch);
- the machine header is ``sha256`` of the OS machine id (never a random value),
  and is omitted when no id is readable — the upstream then answers
  ``machine_required``;
- ``X-DeepAI-Code-Proof`` is generated in-process (``DEEPAI_PROOF=off|random``);
  the app's native ``--attest`` helper is not used at all;
- upstream 3xx (invalid key → login page) is normalized to an auth error
  instead of being followed;
- error bodies are classified into the upstream's terminal/retryable codes
  (``social_login_required``, ``machine_required``, ``lane_version_unsupported``,
  ``check_in_refused``, ``theos_exhausted``, ``session_busy`` …).

The inference path itself stays in the generic OpenAI SDK; this package supplies
credentials, headers, the pre-request check-in ensure, model catalog and the
upstream client helpers.

Module map::

    constants.py   protocol constants
    errors.py      DeepAIHTTPError + classifiers
    machine.py     OS machine fingerprint (+ persisted identity)
    credentials.py credential store (env / CTX cache)
    http.py        transport, apply headers, lane/relay process state
    signin.py      browser sign-in (PKCE + loopback callback)
    lane.py        lane probing and upstream lane observation
    proof.py       X-DeepAI-Code-Proof (in-process modes)
    checkin.py     /theos check-in state machine and quota probes
    endpoints.py   usage / web_search / find_service
    chatbody.py    desktop request-shape helpers
    catalog.py     model catalog and context-limit registration
    hooks.py       SDK header + retry listeners
"""

from __future__ import annotations

from .catalog import (
    get_last_models_error,
    is_deepai_model_metered,
    list_deepai_models_sync,
    register_deepai_model_limits,
)
from .chatbody import chat_body_fallback, ensure_system_message
from .checkin import (
    CHECK_IN_MIN_INTERVAL,
    CHECK_IN_REFUSED_LOCK,
    CHECK_IN_RETRY_INTERVAL,
    Allowance,
    CheckIn,
    CheckInOutcome,
    acknowledge_check_in,
    build_theos_headers,
    ensure_check_in,
    is_check_in_locked,
    lock_check_in,
    needs_check_in,
    theos,
)
from .constants import (
    APP_VERSION,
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
    CODE_NOT_AVAILABLE,
    CODE_NOT_DEEPAI_CODE_MSG,
    CODE_PRO_REQUIRED,
    CODE_RATE_LIMIT,
    CODE_SESSION_BUSY,
    CODE_SOCIAL_LOGIN,
    CODE_THEOS_EXHAUSTED,
    CODE_THEOS_INSUFFICIENT,
    DEFAULT_CHECK_IN_BUDGET,
    DEFAULT_SYSTEM_PROMPT,
    DESKTOP_INFERENCE_HEADERS,
    HEADER_AFFINITY,
    HEADER_BEACON,
    HEADER_CHECK_IN,
    HEADER_INSTANCE,
    HEADER_KEY_NAME,
    HEADER_LANE,
    HEADER_MACHINE,
    HEADER_PROOF,
    LANE_VERSION,
    MAX_JSON_BYTES,
    MODEL_BASE,
    MODELS_TIMEOUT,
    ORIGIN,
    PATH_CHAT,
    PATH_FIND_SERVICE,
    PATH_MODELS,
    PATH_RESPONSES,
    PATH_THEOS,
    PATH_USAGE_SUMMARY,
    PATH_WEB_SEARCH,
    PROOF_ENV,
    PROOF_OFF,
    PROOF_RANDOM,
    THEOS_TIMEOUT,
)
from .credentials import (
    DeepAICredentials,
    clear_deepai_credentials,
    get_deepai_auth_path,
    get_valid_deepai_token_sync,
    is_deepai_logged_in,
    load_deepai_credentials,
    save_deepai_credentials,
)
from .endpoints import find_service, usage_summary, web_search
from .errors import DeepAIHTTPError
from .hooks import register_deepai_headers_listener
from .http import build_headers, get_instance_id, get_origin, mark_relay
from .lane import detect_lane, upstream_lane_version
from .machine import (
    _detect_machine_raw,
    get_deepai_machine_path,
    get_machine_id,
    get_machine_identity,
    machine_fingerprint,
    new_machine_uuid,
)
from .proof import build_call_proof, call_proof_request, check_in_proof_request, proof_mode
from .signin import (
    LOGIN_TIMEOUT,
    LoginError,
    LoginResult,
    exchange_code,
    login,
    new_pkce,
    sign_in_origin,
    sign_in_url,
)

__all__ = [
    "APP_VERSION",
    "CHECK_IN_MIN_INTERVAL",
    "CHECK_IN_REFUSED_LOCK",
    "CHECK_IN_RETRY_INTERVAL",
    "CODE_AUTH_REQUIRED",
    "CODE_CHECK_IN_REFUSED",
    "CODE_EMAIL_UNVERIFIED",
    "CODE_INVALID_API_KEY",
    "CODE_INVALID_REQ",
    "CODE_LANE_UNSUPPORTED",
    "CODE_MACHINE_BOUND",
    "CODE_MACHINE_REQUIRED",
    "CODE_NETWORK_BOUND",
    "CODE_NOT_ACCEPTED_MSG",
    "CODE_NOT_AVAILABLE",
    "CODE_NOT_DEEPAI_CODE_MSG",
    "CODE_PRO_REQUIRED",
    "CODE_RATE_LIMIT",
    "CODE_SESSION_BUSY",
    "CODE_SOCIAL_LOGIN",
    "CODE_THEOS_EXHAUSTED",
    "CODE_THEOS_INSUFFICIENT",
    "DEFAULT_CHECK_IN_BUDGET",
    "DEFAULT_SYSTEM_PROMPT",
    "DESKTOP_INFERENCE_HEADERS",
    "HEADER_AFFINITY",
    "HEADER_BEACON",
    "HEADER_CHECK_IN",
    "HEADER_INSTANCE",
    "HEADER_KEY_NAME",
    "HEADER_LANE",
    "HEADER_MACHINE",
    "HEADER_PROOF",
    "LANE_VERSION",
    "LOGIN_TIMEOUT",
    "MAX_JSON_BYTES",
    "MODELS_TIMEOUT",
    "MODEL_BASE",
    "ORIGIN",
    "PATH_CHAT",
    "PATH_FIND_SERVICE",
    "PATH_MODELS",
    "PATH_RESPONSES",
    "PATH_THEOS",
    "PATH_USAGE_SUMMARY",
    "PATH_WEB_SEARCH",
    "PROOF_ENV",
    "PROOF_OFF",
    "PROOF_RANDOM",
    "THEOS_TIMEOUT",
    "Allowance",
    "CheckIn",
    "CheckInOutcome",
    "DeepAICredentials",
    "DeepAIHTTPError",
    "LoginError",
    "LoginResult",
    "_detect_machine_raw",
    "acknowledge_check_in",
    "build_call_proof",
    "build_headers",
    "build_theos_headers",
    "call_proof_request",
    "chat_body_fallback",
    "check_in_proof_request",
    "clear_deepai_credentials",
    "detect_lane",
    "ensure_check_in",
    "ensure_system_message",
    "exchange_code",
    "find_service",
    "get_deepai_auth_path",
    "get_deepai_machine_path",
    "get_instance_id",
    "get_last_models_error",
    "get_machine_id",
    "get_machine_identity",
    "get_origin",
    "get_valid_deepai_token_sync",
    "is_check_in_locked",
    "is_deepai_logged_in",
    "is_deepai_model_metered",
    "list_deepai_models_sync",
    "load_deepai_credentials",
    "lock_check_in",
    "login",
    "machine_fingerprint",
    "mark_relay",
    "needs_check_in",
    "new_machine_uuid",
    "new_pkce",
    "proof_mode",
    "register_deepai_headers_listener",
    "register_deepai_model_limits",
    "save_deepai_credentials",
    "sign_in_origin",
    "sign_in_url",
    "theos",
    "upstream_lane_version",
    "usage_summary",
    "web_search",
]

# Auto-register on import so the SDK layer picks it up.
register_deepai_headers_listener()
