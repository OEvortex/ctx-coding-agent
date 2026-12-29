"""Exact-literal secret discovery for the share pipeline.

Redaction here is deliberately high precision and low recall: only values that
are known to be secret are replaced. Generic token regexes are noisy enough to
mangle ordinary prose, so anything secret-*shaped* that survives is left to the
TruffleHog backstop instead.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

#: A shell variable is a secret when its name says so.
SENSITIVE_NAME_PARTS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PWD", "COOKIE")

#: Replacing a very short value would shred the transcript, so it is skipped.
MIN_SECRET_LENGTH = 5

#: ``export NAME=value`` with optional quotes. A plain ``NAME=value`` line is
#: not matched: it is usually a local variable, not an exported credential.
_EXPORT = re.compile(r"^export\s+([A-Za-z_][A-Za-z_0-9]*)=[\"']?([^\"'\n#]+)", re.MULTILINE)


@dataclass(frozen=True)
class LiteralSecret:
    """One known secret and the placeholder that replaces it."""

    name: str
    value: str
    replacement: str


def looks_sensitive_name(name: str) -> bool:
    upper = name.upper()
    return any(part in upper for part in SENSITIVE_NAME_PARTS)


def build_literal_secrets(env_file: str | Path, secret_inputs: list[str]) -> list[LiteralSecret]:
    """Every known secret, longest value first.

    Longest-first matters: with ``sk-abc`` and ``sk-abcdef123`` both known,
    replacing the short one first would leave ``[REDACTED_X]def123`` -- a
    fragment of the real secret.
    """
    found: dict[str, str] = {}

    env_path = Path(env_file).expanduser()
    if env_path.is_file():
        try:
            content = env_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            content = ""
        for match in _EXPORT.finditer(content):
            name = match.group(1)
            value = match.group(2).strip().rstrip("\"'")
            if looks_sensitive_name(name) and len(value) >= MIN_SECRET_LENGTH:
                found[name] = value

    index = 1
    for raw in secret_inputs:
        candidate = Path(raw).expanduser()
        if candidate.is_file():
            try:
                lines = candidate.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                lines = []
            for line in lines:
                value = line.strip()
                if value:
                    found[f"SECRET_{index}"] = value
                    index += 1
            continue
        if raw:
            found[f"SECRET_{index}"] = raw
            index += 1

    ordered = sorted(found.items(), key=lambda item: len(item[1]), reverse=True)
    return [
        LiteralSecret(name=name, value=value, replacement=f"[REDACTED_{name}]")
        for name, value in ordered
    ]


def count_occurrences(text: str, value: str) -> int:
    if not value:
        return 0
    return text.count(value)


def compute_secret_hash(env_file: str | Path, secret_inputs: list[str]) -> str:
    """A stable digest of the secret set, so changing it invalidates the cache."""
    values = sorted(secret.value for secret in build_literal_secrets(env_file, secret_inputs))
    digest = hashlib.sha256("\n".join(values).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"
