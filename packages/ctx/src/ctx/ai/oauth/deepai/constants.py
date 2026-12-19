"""Wire-protocol constants for the DeepAI Code upstream.

Mirrors ``~/DeepAICode2API/internal/model/types.go``. Everything here is
observable over plain HTTPS: no value describes an installed copy of the
DeepAI Code app.
"""

from __future__ import annotations

#: Billing lane. The lane gate is a server-side window, not a constant, so this
#: tracks the current desktop protocol (0.3.59 / lane 10; lane 9 now answers
#: 426 ``lane_version_unsupported`` and lane 11 does not exist yet).
LANE_VERSION = "10"

#: Client version reported in the beacon ``v=`` field and the check-in proof.
APP_VERSION = "0.3.59"

ORIGIN = "https://api.deepai.org"
#: Alternate production host the desktop app may request through (0.3.50+).
ALTERNATE_ORIGIN = "https://api2.deepai.org"
MODEL_BASE = "/deepai_code"

# Upstream paths (relative to ``MODEL_BASE``; ``PATH_USAGE_SUMMARY`` is a
# root path and uses ``root_path=True``).
PATH_MODELS = "/models"
PATH_CHAT = "/chat/completions"
PATH_RESPONSES = "/responses"
PATH_THEOS = "/theos"
PATH_WEB_SEARCH = "/web_search"
PATH_FIND_SERVICE = "/find_service"
PATH_USAGE_SUMMARY = "/get_usage_summary"
PATH_SIGN_IN = "/desktop_auth/"
PATH_EXCHANGE = "/desktop_auth/exchange/"
PATH_EXCHANGE_V2 = "/desktop_auth/exchange/v2/"

# PKCE (RFC 7636) parameter names, as the desktop client sends them.
PKCE_PARAM_CHALLENGE = "code_challenge"
PKCE_PARAM_VERIFIER = "code_verifier"
PKCE_METHOD_PARAM = "code_challenge_method"
PKCE_METHOD_S256 = "S256"

# Request header names.
HEADER_KEY_NAME = "Api-Key"
HEADER_LANE = "X-DeepAI-Code-Theos"
HEADER_MACHINE = "X-DeepAI-Code-Machine"
HEADER_AFFINITY = "X-Session-Affinity"
HEADER_INSTANCE = "X-DeepAI-Code-Instance"
HEADER_CHECK_IN = "X-DeepAI-Code-Check-In"
HEADER_BEACON = "X-DeepAI-Code-Beacon"
HEADER_PROOF = "X-DeepAI-Code-Proof"

# Upstream error codes.
CODE_SESSION_BUSY = "session_busy"
CODE_LANE_UNSUPPORTED = "lane_version_unsupported"
CODE_SOCIAL_LOGIN = "social_login_required"
CODE_MACHINE_REQUIRED = "machine_required"
CODE_EMAIL_UNVERIFIED = "email_unverified"
CODE_AUTH_REQUIRED = "auth_required"
CODE_INVALID_API_KEY = "invalid_api_key"
CODE_INVALID_REQ = "invalid_request_error"
CODE_CHECK_IN_REFUSED = "check_in_refused"
CODE_THEOS_EXHAUSTED = "theos_exhausted"
CODE_THEOS_INSUFFICIENT = "theos_insufficient"
CODE_MACHINE_BOUND = "machine_bound"
CODE_NETWORK_BOUND = "network_bound"
CODE_PRO_REQUIRED = "pro_required"
CODE_RATE_LIMIT = "rate_limit_exceeded"
CODE_NOT_AVAILABLE = "not_available"
#: The two measured wordings of the "not a DeepAI Code request body" 400.
CODE_NOT_DEEPAI_CODE_MSG = "not one deepai code sends"
CODE_NOT_ACCEPTED_MSG = "this request cannot be accepted"

#: Response bodies this module reads (model catalog / quota / search).
MAX_JSON_BYTES = 8 << 20

#: Catalog fetch budget. The desktop raised ``/models`` from 5s to 30s in 0.3.44.
MODELS_TIMEOUT = 30.0

#: Default budget for the pre-inference check-in. ``DEEPAI_CHECKIN_BUDGET``
#: (seconds, float) overrides. The desktop's own cap for the whole /theos call
#: is 30s, so this is a fail-fast value for the interactive path.
DEFAULT_CHECK_IN_BUDGET = 10.0

#: ``/theos`` call budget for direct probes (quota checks, catalog path).
THEOS_TIMEOUT = 10.0

#: Headers the desktop client sends on inference requests. It goes through
#: Node's ``fetch`` (undici), which emits exactly these — no browser UA and no
#: ``sec-ch-ua``. Sending a Chrome fingerprint here would advertise "I am not
#: the client" on the one endpoint that matters.
DESKTOP_INFERENCE_HEADERS: dict[str, str] = {
    "User-Agent": "node",
    "Accept": "*/*",
    "Accept-Language": "*",
    "Sec-Fetch-Mode": "cors",
}

# ── Lane proof ───────────────────────────────────────────────────────────────
#
# The installed app signs check-ins and model calls with a native helper that
# holds that build's signing key. This client never runs such a binary; it
# either omits the header (``off``, the default — the upstream does not
# validate it) or emits a protocol-shaped random value (``random``), which is
# an explicit claim of "protocol-compatible", not of attestation.

PROOF_ENV = "DEEPAI_PROOF"
PROOF_OFF = "off"
PROOF_RANDOM = "random"

# ── Chat body shaping ────────────────────────────────────────────────────────

#: Fallback system prompt when the upstream rejects a body-less request.
DEFAULT_SYSTEM_PROMPT = "You are a helpful AI assistant. Answer the user's request directly."

#: Fields the desktop client sends on chat requests (plus sampling knobs that
#: change semantics — dropping them would silently alter the request).
DESKTOP_CHAT_KEYS = frozenset(
    {
        "model",
        "messages",
        "tools",
        "tool_choice",
        "parallel_tool_calls",
        "max_tokens",
        "max_completion_tokens",
        "temperature",
        "top_p",
        "stop",
        "stream",
        "stream_options",
        "store",
        "seed",
        "service_tier",
        "reasoning_effort",
        "prompt_cache_key",
    }
)
