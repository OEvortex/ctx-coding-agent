"""Credential storage for the DeepAI Code upstream.

Priority (mirrors the CLI's own lookup plus ctx's cache):

1. ``DEEPAI_CODE_TOKEN`` (the CLI's token env var) or ``DEEPAI_API_KEY``;
2. the CTX cache (``~/.ctx/deepai_auth.json``);
3. the DeepAI Code CLI's saved account
   (``~/.deepai-code/userdata/secrets/deepai-account.bin``, ``DAS1``-sealed
   AES-256-GCM or plaintext JSON from older builds).

Only the saved account is read from the CLI data directory; ctx never writes
there. ``DAS2`` (OS keyring) and ``DAS3`` (systemd credential) files need keys
this process does not have and read as "no credentials".
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from ctx.core.paths import get_config_dir

from .constants import (
    CLI_ACCOUNT_SECRET,
    CLI_HOME_DIRNAME,
    CLI_HOME_ENV,
    DAS1_KEY_LABEL,
    DAS1_MAGIC,
    DAS2_MAGIC,
    DAS3_MAGIC,
    ENV_API_KEY,
    ENV_CODE_TOKEN,
)
from .machine import get_machine_id, get_machine_identity


@dataclass
class DeepAICredentials:
    """Credentials for the DeepAI Code upstream API."""

    api_key: str
    username: str | None = None
    is_pro: bool = False
    machine_id: str = ""  # SHA256 hex of the machine UUID
    machine_uuid: str = ""  # per-account random UUID for independent allowances

    # Check-in state (transient — not persisted). The authoritative state lives
    # in the per-key check-in store below; these fields remain as a per-object
    # override for tests and one-shot callers.
    check_in_nonce: str | None = field(default=None, repr=False)
    check_in_seconds: int = field(default=600, repr=False)
    check_in_noted_at: float = field(default=0.0, repr=False)
    check_in_acked_at: float = field(default=0.0, repr=False)
    check_in_refused_until: float = field(default=0.0, repr=False)
    process_start: float = field(default_factory=time.time, repr=False)


def get_deepai_auth_path() -> Path:
    """Path where CTX caches DeepAI credentials."""
    return get_config_dir() / "deepai_auth.json"


def _cli_home() -> Path:
    """The DeepAI Code CLI's data directory (``T3CODE_HOME`` / ``DEEPAI_CODE_HOME``)."""
    for name in CLI_HOME_ENV:
        raw = os.environ.get(name, "").strip()
        if raw:
            return Path(raw).expanduser()
    return Path.home() / CLI_HOME_DIRNAME


def get_deepai_native_path() -> Path:
    """Path where the DeepAI Code CLI stores its saved account."""
    return _cli_home().joinpath(*CLI_ACCOUNT_SECRET)


def _env_api_key() -> str:
    for name in (ENV_CODE_TOKEN, ENV_API_KEY):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def _open_deepai_secret(path: Path) -> str | None:
    """Return the plaintext of a CLI secret file, or ``None``.

    ``DAS1`` layout is ``magic(4) | iv(12) | gcm_auth_tag(16) | ciphertext``
    sealed with AES-256-GCM under ``sha256("deepai-code saved secret v1")``
    and no AAD. Older builds wrote plaintext JSON. ``DAS2`` / ``DAS3`` need a
    key this process does not hold, so they read as absent.
    """
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    tag = raw[:4]
    if tag in (DAS1_MAGIC, DAS2_MAGIC, DAS3_MAGIC):
        if tag != DAS1_MAGIC or len(raw) < 32:
            return None
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError:  # pragma: no cover
            return None
        key = hashlib.sha256(DAS1_KEY_LABEL.encode()).digest()
        try:
            # AESGCM.decrypt wants ciphertext || auth_tag, so the 16-byte tag
            # trails the body.
            body = AESGCM(key).decrypt(raw[4:16], raw[32:] + raw[16:32], None)
        except Exception:  # noqa: BLE001
            return None
        return body.decode("utf-8", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _load_cli_credentials(machine_id: str, machine_uuid: str) -> DeepAICredentials | None:
    """Read the DeepAI Code CLI's saved account (``deepai-account.bin``)."""
    raw = _open_deepai_secret(get_deepai_native_path())
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    api_key = str(data.get("apiKey") or "").strip()
    if not api_key:
        return None
    return DeepAICredentials(
        api_key=api_key,
        username=data.get("username") if isinstance(data.get("username"), str) else None,
        is_pro=bool(data.get("isPro", False)),
        machine_id=machine_id,
        machine_uuid=machine_uuid,
    )


def load_deepai_credentials() -> DeepAICredentials | None:
    """Load DeepAI credentials.

    Priority:
    1. ``DEEPAI_CODE_TOKEN`` / ``DEEPAI_API_KEY`` environment variables
    2. CTX cached file (``~/.ctx/deepai_auth.json``)
    3. DeepAI Code CLI saved account (``~/.deepai-code/userdata/secrets``)

    The machine identity is read from (or created once in)
    ``~/.ctx/deepai_machine.json``, so every request presents the same
    fingerprint — the upstream grants free Theos per machine per day.
    """
    machine_id, machine_uuid = get_machine_id(), get_machine_identity()[1]
    env_key = _env_api_key()

    path = get_deepai_auth_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            cached_key = str(data.get("api_key") or "").strip()
            if cached_key:
                return DeepAICredentials(
                    api_key=env_key or cached_key,
                    username=data.get("username"),
                    is_pro=bool(data.get("is_pro", False)),
                    machine_id=machine_id,
                    machine_uuid=str(data.get("machine_uuid") or machine_uuid),
                )
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError):
            pass

    if env_key:
        return DeepAICredentials(api_key=env_key, machine_id=machine_id, machine_uuid=machine_uuid)

    return _load_cli_credentials(machine_id, machine_uuid)


def save_deepai_credentials(creds: DeepAICredentials) -> None:
    """Persist DeepAI credentials to the CTX cache directory."""
    path = get_deepai_auth_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "api_key": creds.api_key,
        "username": creds.username,
        "is_pro": creds.is_pro,
        "machine_id": creds.machine_id,
        "machine_uuid": creds.machine_uuid,
    }
    # Strip None values
    data = {k: v for k, v in data.items() if v is not None and v != ""}
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    with contextlib.suppress(OSError):
        path.chmod(0o600)


def clear_deepai_credentials() -> None:
    """Remove the CTX-cached DeepAI credentials (leaves the CLI account intact)."""
    path = get_deepai_auth_path()
    if path.exists():
        with contextlib.suppress(OSError):
            path.unlink()


def is_deepai_logged_in() -> bool:
    """Return True if we have a usable DeepAI API key."""
    return load_deepai_credentials() is not None


def get_valid_deepai_token_sync() -> str | None:
    """Return the current API key (no async refresh needed — key is static)."""
    creds = load_deepai_credentials()
    if creds and creds.api_key:
        return creds.api_key
    return None
