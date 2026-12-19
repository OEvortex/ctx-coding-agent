"""Machine fingerprint: ``sha256`` of an OS-level machine id.

The upstream grants a daily free-Theos allowance per machine, so the header
must be stable across restarts. Only OS identifiers are read (SMBIOS UUID /
``/etc/machine-id``) — never anything installed by the DeepAI Code app.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

from ctx.core.paths import get_config_dir

_MACHINE_UUID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)
_SMBIOS_PLACEHOLDERS = {
    "00000000-0000-0000-0000-000000000000",
    "ffffffff-ffff-ffff-ffff-ffffffffffff",
    "03000200-0400-0500-0006-000700080009",
}


def _run_machine_probe(command: list[str]) -> str:
    try:
        return subprocess.run(
            command, capture_output=True, text=True, timeout=10, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _valid_machine_uuid(value: str) -> str:
    match = _MACHINE_UUID.search(value)
    if not match:
        return ""
    found = match.group(0).lower()
    return "" if found in _SMBIOS_PLACEHOLDERS else found


def _detect_machine_raw() -> str:
    """Detect the machine's raw identifier.

    - macOS: IOPlatformUUID (survives reinstalling the OS);
    - Windows: SMBIOS UUID, else MachineGuid when the firmware ships a
      placeholder;
    - Linux: systemd machine-id only, 32-char lowercase hex, all-zero rejected
      (``/sys/class/dmi/id/product_uuid`` is deliberately not used — firmware
      placeholders make it unstable).
    """
    if sys.platform == "darwin":
        output = _run_machine_probe(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"])
        match = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', output)
        return _valid_machine_uuid(match.group(1)) if match else ""
    if sys.platform == "win32":
        output = _run_machine_probe(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "(Get-CimInstance Win32_ComputerSystemProduct).UUID",
            ]
        )
        found = _valid_machine_uuid(output)
        if found:
            return found
        output = _run_machine_probe(
            ["reg", "query", "HKLM\\SOFTWARE\\Microsoft\\Cryptography", "/v", "MachineGuid"]
        )
        match = re.search(r"MachineGuid\s+REG_SZ\s+(\S+)", output)
        return _valid_machine_uuid(match.group(1)) if match else ""
    for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            raw = Path(path).read_text().strip().lower()
        except (OSError, ValueError):
            continue
        if len(raw) == 32 and all(c in "0123456789abcdef" for c in raw) and raw.strip("0"):
            return raw
    return ""


def machine_fingerprint(raw: str) -> str:
    """SHA256 hex digest of the raw machine ID (what the server expects)."""
    raw = raw.strip().lower()
    if not raw:
        return ""
    return hashlib.sha256(raw.encode()).hexdigest()


def new_machine_uuid() -> str:
    """Generate a fresh random UUIDv4 for a per-account machine fingerprint."""
    return str(uuid.uuid4())


#: The OS probe, memoized. On Windows it runs PowerShell and the registry, on
#: macOS ``ioreg``; it used to run on every request that built headers.
_RAW_MACHINE_ID: str | None = None


def _detected_fingerprint() -> str:
    """Fingerprint of the OS machine id, or ``""`` when it cannot be read.

    ``DEEPAI_MACHINE_ID`` is checked live so an override still wins; the
    expensive OS detection behind it runs once per process.
    """
    global _RAW_MACHINE_ID
    raw = os_env_machine_id()
    if not raw:
        if _RAW_MACHINE_ID is None:
            _RAW_MACHINE_ID = _detect_machine_raw()
        raw = _RAW_MACHINE_ID
    return machine_fingerprint(raw) if raw else ""


def os_env_machine_id() -> str:
    """Explicit ``DEEPAI_MACHINE_ID`` override (raw id, not the digest)."""
    import os

    return os.environ.get("DEEPAI_MACHINE_ID", "").strip()


def get_machine_id() -> str:
    """Return sha256(OS machine id), or ``""`` when no id is readable.

    Mirrors the desktop: there is no fallback value. A build that cannot read
    the id omits ``X-DeepAI-Code-Machine``, and the upstream answers metered
    calls with ``machine_required`` rather than silently binding an unrelated
    (per-install) fingerprint, which would also forfeit the daily per-machine
    Theos grant.
    """
    return _detected_fingerprint()


# ── Machine identity (persisted) ─────────────────────────────────────────────
#
# Two values, written once to ``~/.ctx/deepai_machine.json``:
#
#   machine_id   sha256(/etc/machine-id) — empty when the OS id is unreadable
#   machine_uuid legacy per-install UUID (older builds); no longer used for any
#                wire header, kept only so existing auth files keep parsing.
#
# The machine header itself is recomputed from the OS id on every load.

_MACHINE_IDENTITY: tuple[str, str] | None = None


def get_deepai_machine_path() -> Path:
    """Path where CTX caches the DeepAI machine identity."""
    return get_config_dir() / "deepai_machine.json"


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return True


def _write_machine_identity(machine_id: str, machine_uuid: str) -> None:
    path = get_deepai_machine_path()
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"machine_id": machine_id, "machine_uuid": machine_uuid}, indent=2),
            encoding="utf-8",
        )
        path.chmod(0o600)


def _load_machine_identity() -> tuple[str, str]:
    """Read (or create once, then persist) the machine id and install UUID."""
    path = get_deepai_machine_path()
    data: dict[str, Any] = {}
    with contextlib.suppress(OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError):
        if path.exists():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded

    stored_id = str(data.get("machine_id") or "").strip()
    machine_uuid = str(data.get("machine_uuid") or "").strip()

    # Always recompute: an auth file written by an older CTX may hold a
    # fingerprint of a random UUID, which is not the value the server expects.
    machine_id = _detected_fingerprint()
    changed = machine_id != stored_id
    if not _is_uuid(machine_uuid):
        machine_uuid = str(uuid.uuid4())
        changed = True
    if changed:
        _write_machine_identity(machine_id, machine_uuid)
    return machine_id, machine_uuid


def get_machine_identity() -> tuple[str, str]:
    """Return the memoized ``(machine_id, machine_uuid)`` pair.

    ``machine_id`` is the current OS fingerprint (possibly ``""``);
    ``machine_uuid`` is legacy state and is not sent upstream.
    """
    global _MACHINE_IDENTITY
    if _MACHINE_IDENTITY is None:
        _MACHINE_IDENTITY = _load_machine_identity()
    return _MACHINE_IDENTITY
