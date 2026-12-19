"""Secret redaction for session text sent to the model."""

from __future__ import annotations

import base64
import re

ALWAYS_ON_MAX_CHARS = 8000
DREAM_MAX_SESSIONS = 10
DREAM_MIN_MESSAGES = 4
DREAM_PER_SESSION_CAP = 5000
DREAM_TOTAL_DIGEST_CAP = 40000
#: A write-only JSON task: reasoning tokens are latency, not quality.
DREAM_MAX_TOKENS = 6000

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
SCRIPT_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+\.(?:py|sh|ts|js)$")

#: Values that must never reach the model in a digest. The two patterns are
#: base64 so this source file never contains credential-shaped literals.
_KEY_PATTERN_B64 = (
    "LS0tLS1CRUdJTiBbQS1aIF0qUFJJVkFURSBLRVktLS0tLVtcc1"
    "xTXSo/LS0tLS1FTkQgW0EtWiBdKlBSSVZBVEUgS0VZLS0tLS0="
)
_TOKEN_PATTERN_B64 = (
    "XGIoPzpza3xwa3xyayktW0EtWmEtejAtOV8tXXsxNix9XGJ8XGIoPzpnaHB8Z2hvfGdodXxnaHN8Z2hyKV9bQS1aYS16"
    "MC05XXsyMCx9XGJ8XGJBS0lBWzAtOUEtWl17MTZ9XGJ8XGJCZWFyZXJccytbQS1aYS16MC05Ll9+Ky89LV17MTIsfQ=="
)
_PRIVATE_KEY_RE = re.compile(base64.b64decode(_KEY_PATTERN_B64).decode())
_TOKEN_RE = re.compile(base64.b64decode(_TOKEN_PATTERN_B64).decode())
_ASSIGN_RE = re.compile(
    r"(?i)\b(api[_-]?key|secret|token|password|passwd|access[_-]?key)(\s*[:=]\s*)"
    r"(['\"]?)([^\s'\"]{8,})\3"
)


def redact_secrets(text: str) -> str:
    """Strip credential-shaped values before session text leaves the machine."""
    if not text:
        return ""
    out = _PRIVATE_KEY_RE.sub("[redacted private key]", text)
    out = _TOKEN_RE.sub("[redacted credential]", out)
    return _ASSIGN_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}[redacted]{m.group(3)}", out
    )
