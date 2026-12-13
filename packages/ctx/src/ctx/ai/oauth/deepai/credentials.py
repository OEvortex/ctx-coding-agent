"""Credential storage for the DeepAI Code upstream.

Credentials come from ``DEEPAI_API_KEY`` or the CTX cache
(``~/.ctx/deepai_auth.json``). Nothing is read from, or written to, a DeepAI
Code installation: the gateway is a standalone client and an API key is all
the upstream needs.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from ctx.core.paths import get_config_dir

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


def load_deepai_credentials() -> DeepAICredentials | None:
    """Load DeepAI credentials.

    Priority:
    1. ``DEEPAI_API_KEY`` environment variable
    2. CTX cached file (``~/.ctx/deepai_auth.json``)

    The machine identity is read from (or created once in)
    ``~/.ctx/deepai_machine.json``, so every request presents the same
    fingerprint — the upstream grants free Theos per machine per day.
    """
    machine_id, machine_uuid = get_machine_id(), get_machine_identity()[1]
    env_key = os.environ.get("DEEPAI_API_KEY", "").strip()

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

    return None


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
    """Remove the CTX-cached DeepAI credentials."""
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
