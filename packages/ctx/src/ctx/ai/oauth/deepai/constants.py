"""Wire-protocol constants for the DeepAI Code upstream (CLI 0.3.61, lane 10).

Reverse engineered from the installed ``deepai-code`` 0.3.61 binary and the Go
reference gateway in ``~/DeepAICode2API/internal/model/types.go``. Everything
here is observable over plain HTTPS.
"""

from __future__ import annotations

# ── Protocol version ─────────────────────────────────────────────────────────

#: Billing lane sent as ``X-DeepAI-Code-Theos``. The lane gate is a server-side
#: window, not a constant: 0.3.61 sends lane 10 and older lanes answer 426
#: ``lane_version_unsupported``.
LANE_VERSION = "10"

#: Client version reported in the beacon ``v=`` field and the check-in proof.
APP_VERSION = "0.3.61"

# ── Origins ──────────────────────────────────────────────────────────────────

#: Default API origin (0.3.61): model calls, ``/theos``, ``/models`` and the
#: desktop/device sign-in exchanges all go here unless
#: ``T3CODE_DEEPAI_API2=false`` selects the alternate host.
ORIGIN = "https://api2.deepai.org"
ALTERNATE_ORIGIN = "https://api.deepai.org"

#: Browser pages (desktop auth, device approval) stay on the primary host even
#: when API calls go through ``api2`` — the CLI does the same.
SIGN_IN_ORIGIN = "https://api.deepai.org"
#: DeepAI Connect device-enrollment approval page host.
CONNECT_ORIGIN = "https://deepai.org"

MODEL_BASE = "/deepai_code"

# ── Environment variables ────────────────────────────────────────────────────

#: Token read by the CLI itself (overrides its saved account file).
ENV_CODE_TOKEN = "DEEPAI_CODE_TOKEN"
#: ctx's own API-key override (kept for backward compatibility).
ENV_API_KEY = "DEEPAI_API_KEY"
#: Explicit API origin override for ctx (absolute http/https URL).
ENV_API_ORIGIN = "DEEPAI_API_ORIGIN"
#: The CLI's own switch: ``false`` moves the API origin back to api.deepai.org.
ENV_API2_DISABLE = "T3CODE_DEEPAI_API2"

#: CLI data directory switches (``T3CODE_HOME`` wins over ``DEEPAI_CODE_HOME``,
#: default ``~/.deepai-code``).
CLI_HOME_ENV = ("T3CODE_HOME", "DEEPAI_CODE_HOME")
CLI_HOME_DIRNAME = ".deepai-code"

#: Relative path of the CLI's saved account inside its home.
CLI_ACCOUNT_SECRET = ("userdata", "secrets", "deepai-account.bin")

#: Legacy CLI_ACCOUNT_SECRET file format: ``DAS1`` is AES-256-GCM sealed with
#: ``sha256(DAS1_KEY_LABEL)`` and layout ``magic(4) | iv(12) | tag(16) | ct``.
#: ``DAS2`` uses the OS keyring and ``DAS3`` a systemd service credential; both
#: need keys this process does not have. Older builds wrote plaintext JSON.
DAS1_MAGIC = b"DAS1"
DAS2_MAGIC = b"DAS2"
DAS3_MAGIC = b"DAS3"
DAS1_KEY_LABEL = "deepai-code saved secret v1"

# ── Upstream paths ───────────────────────────────────────────────────────────

# Paths relative to ``MODEL_BASE`` (``PATH_USAGE_SUMMARY`` is a root path and
# uses ``root_path=True``).
PATH_MODELS = "/models"
PATH_CHAT = "/chat/completions"
PATH_RESPONSES = "/responses"
PATH_THEOS = "/theos"
PATH_WEB_SEARCH = "/web_search"
PATH_FIND_SERVICE = "/find_service"
PATH_USAGE_SUMMARY = "/get_usage_summary"

# Browser desktop sign-in (PKCE + loopback callback).
PATH_SIGN_IN = "/desktop_auth/"
PATH_EXCHANGE = "/desktop_auth/exchange/"
PATH_EXCHANGE_V2 = "/desktop_auth/exchange/v2/"

# Device-code sign-in ("Sign in with a code").
PATH_DEVICE_START = "/device_auth/"
PATH_DEVICE_TOKEN = "/device_auth/token/"
#: Approval page path on SIGN_IN_ORIGIN (``?code=XXXX-XXXX``).
PATH_DEVICE_PAGE = "/deepai_code/device/"

# DeepAI Connect (remote hosts, optional account feature).
PATH_CONNECT = "/deepai_code/connect/"
PATH_CONNECT_APPROVE = "/deepai_code/connect/approve/"

# Device-flow response validation (mirrors the CLI).
DEVICE_CODE_PATTERN = r"^[A-Za-z0-9_-]{32,128}$"
USER_CODE_PATTERN = r"^[A-Z]{4}-[A-Z]{4}$"
CONNECT_TOKEN_PATTERN = r"^dc_[A-Za-z0-9_-]{43}$"
ACCOUNT_ID_PATTERN = r"^[1-9][0-9]{0,19}$"
DEVICE_INTERVAL_DEFAULT = 5
DEVICE_INTERVAL_MAX = 60
DEVICE_EXPIRY_DEFAULT = 600
DEVICE_EXPIRY_MAX = 3600

# PKCE (RFC 7636) parameter names, as the desktop client sends them.
PKCE_PARAM_CHALLENGE = "code_challenge"
PKCE_PARAM_VERIFIER = "code_verifier"
PKCE_METHOD_PARAM = "code_challenge_method"
PKCE_METHOD_S256 = "S256"

# ── Request headers ──────────────────────────────────────────────────────────

HEADER_KEY_NAME = "Api-Key"
HEADER_LANE = "X-DeepAI-Code-Theos"
HEADER_MACHINE = "X-DeepAI-Code-Machine"
HEADER_AFFINITY = "X-Session-Affinity"
HEADER_INSTANCE = "X-DeepAI-Code-Instance"
HEADER_CHECK_IN = "X-DeepAI-Code-Check-In"
HEADER_BEACON = "X-DeepAI-Code-Beacon"
HEADER_PROOF = "X-DeepAI-Code-Proof"
HEADER_SURFACE = "X-DeepAI-Code-Surface"
CLI_USER_AGENT = f"DeepAICode-CLI/{APP_VERSION}"

# ── Upstream error codes ─────────────────────────────────────────────────────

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

# ── Timeouts and limits ──────────────────────────────────────────────────────

#: Response bodies this module reads (model catalog / quota / search).
MAX_JSON_BYTES = 8 << 20

#: Catalog fetch budget. The CLI raised ``/models`` from 5s to 30s in 0.3.44.
MODELS_TIMEOUT = 30.0

#: Default budget for the pre-inference check-in. ``DEEPAI_CHECKIN_BUDGET``
#: (seconds, float) overrides. The CLI's own cap for /theos is 30s.
DEFAULT_CHECK_IN_BUDGET = 10.0

#: ``/theos`` call budget for direct probes (quota checks, catalog path).
THEOS_TIMEOUT = 10.0

#: Headers the CLI sends on inference requests. It goes through Node's
#: ``fetch`` (undici), which emits exactly these — no browser UA and no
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
