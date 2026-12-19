"""Digesting recent sessions into a compact summary for the model."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ctx.core import store

from .redaction import (
    DREAM_MAX_SESSIONS,
    DREAM_MIN_MESSAGES,
    DREAM_PER_SESSION_CAP,
    DREAM_TOTAL_DIGEST_CAP,
    redact_secrets,
)

USER_MESSAGES_IN_DIGEST = 7
COMMANDS_IN_DIGEST = 10
ERRORS_IN_DIGEST = 8
FILES_IN_DIGEST = 15
NOTE_IN_DIGEST = 350


@dataclass
class SessionDigest:
    """One session, shrunk to what a consolidation pass can learn from."""

    id: str
    message_count: int
    compactions: int
    tool_errors: int
    digest: str


def _clip(text: str, limit: int) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: max(0, limit - 1)] + "…"


def as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str):
        try:
            return as_datetime(datetime.fromisoformat(value))
        except ValueError:
            return None
    return None


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(part.get("text") or "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


def _call_argument(arguments: Any, *keys: str) -> str:
    if not isinstance(arguments, dict):
        return ""
    for key in keys:
        value = arguments.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def digest_session(
    session_id: str, entries: Iterable[dict[str, Any]], modified: Any = None
) -> SessionDigest | None:
    """One session's digest, or ``None`` when it is too short or is a /dream run."""
    message_count = 0
    compactions = 0
    tool_errors = 0
    user_messages: list[str] = []
    commands: list[str] = []
    files_touched: set[str] = set()
    errors: list[str] = []
    notes: list[str] = []

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        kind = entry.get("type")
        if kind == "compaction":
            compactions += 1
            summary = entry.get("summary")
            if isinstance(summary, str) and summary.strip():
                notes.append(f"[compaction summary] {_clip(summary, 600)}")
            continue
        if kind != "message":
            continue
        message = entry.get("message")
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        content = message.get("content")
        if role == "user":
            text = _content_text(content).strip()
            if not text:
                continue
            if re.match(r"^/dream(?:\s|$)", text):
                return None
            message_count += 1
            user_messages.append(_clip(text, 600))
        elif role == "assistant":
            message_count += 1
            parts = content if isinstance(content, list) else []
            for part in parts:
                if not isinstance(part, dict) or part.get("type") != "tool_call":
                    continue
                arguments = part.get("arguments")
                name = str(part.get("name") or "").lower()
                if name in ("bash", "shell", "powershell"):
                    command = _call_argument(arguments, "command", "cmd")
                    if command:
                        commands.append(_clip(command, 200))
                path = _call_argument(arguments, "path", "file_path")
                if path:
                    files_touched.add(_clip(path, 160))
            text = _content_text(content).strip()
            if text:
                notes.append(_clip(text, NOTE_IN_DIGEST))
        elif role == "tool_result":
            if message.get("is_error"):
                tool_errors += 1
                tool = str(message.get("tool_name") or "tool")
                body = _content_text(content) or "(error)"
                errors.append(f"{tool}: {_clip(body, 260)}")

    if message_count < DREAM_MIN_MESSAGES:
        return None

    moment = as_datetime(modified)
    stamp = moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M") if moment else "unknown time"
    counts = [f"{message_count} msgs", f"{tool_errors} tool errors"]
    if compactions:
        counts.append(f"{compactions} compactions")
    sections = [f"### Session {session_id[:12]} ({stamp} UTC, {', '.join(counts)})"]
    if user_messages:
        picked = (
            user_messages
            if len(user_messages) <= USER_MESSAGES_IN_DIGEST
            else [user_messages[0], *user_messages[-6:]]
        )
        sections.append("User messages:\n" + "\n".join(f"- {text}" for text in picked))
    if errors:
        unique = list(dict.fromkeys(errors))[-ERRORS_IN_DIGEST:]
        sections.append("Tool errors:\n" + "\n".join(f"- {err}" for err in unique))
    if commands:
        unique_cmds = list(dict.fromkeys(commands))[-COMMANDS_IN_DIGEST:]
        sections.append("Commands run:\n" + "\n".join(f"- {cmd}" for cmd in unique_cmds))
    if files_touched:
        sections.append("Files touched: " + ", ".join(sorted(files_touched)[:FILES_IN_DIGEST]))
    if notes:
        sections.append("Closing notes:\n" + "\n".join(f"- {note}" for note in notes[-2:]))
    full = redact_secrets("\n\n".join(sections))
    digest = (
        full if len(full) <= DREAM_PER_SESSION_CAP else full[: DREAM_PER_SESSION_CAP - 1] + "…"
    )
    return SessionDigest(
        id=session_id,
        message_count=message_count,
        compactions=compactions,
        tool_errors=tool_errors,
        digest=digest,
    )


def scan_sessions(
    sessions: Iterable[Any],
    *,
    since_iso: str | None = None,
    exclude_id: str | None = None,
    max_sessions: int = DREAM_MAX_SESSIONS,
) -> list[SessionDigest]:
    """Digest the most recent sessions for one folder, oldest first.

    ``sessions`` is any iterable of session info objects (``SessionInfo`` from
    ``ctx.agent.session``) carrying ``id``, ``path`` and ``modified``.
    """
    since = as_datetime(since_iso) if since_iso else None
    candidates: list[tuple[datetime, Any]] = []
    for info in sessions:
        moment = as_datetime(getattr(info, "modified", None))
        if moment is None:
            continue
        if since is not None and moment <= since:
            continue
        if exclude_id and str(getattr(info, "id", "")) == exclude_id:
            continue
        candidates.append((moment, info))
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    digests: list[SessionDigest] = []
    for moment, info in candidates:
        if len(digests) >= max_sessions:
            break
        try:
            entries = store.session_entries(str(getattr(info, "path", "")))
        except Exception:  # noqa: BLE001, S112 - one bad session must not stop the pass
            continue
        digest = digest_session(str(getattr(info, "id", "")), entries, moment)
        if digest is not None:
            digests.append(digest)
    return list(reversed(digests))


def combine_digests(digests: Sequence[SessionDigest]) -> str:
    """Join digests newest-first within the total cap, so old sessions drop first."""
    parts: list[str] = []
    total = 0
    for digest in digests:
        if total + len(digest.digest) + 2 > DREAM_TOTAL_DIGEST_CAP:
            break
        parts.append(digest.digest)
        total += len(digest.digest) + 2
    return "\n\n".join(parts)


# -- state ----------------------------------------------------------------


def repo_key(cwd: str | Path) -> str:
    return hashlib.sha256(str(Path(cwd).resolve()).encode()).hexdigest()[:16]


def _state_key(cwd: str | Path) -> str:
    return f"dream:{repo_key(cwd)}"


def load_state(cwd: str | Path) -> dict[str, Any]:
    raw = store.get_meta(_state_key(cwd))
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def mark_completed(cwd: str | Path, now: datetime | None = None) -> None:
    stamp = (now or datetime.now(UTC)).isoformat()
    store.set_meta(_state_key(cwd), json.dumps({"lastDreamAt": stamp}))


def reset_state(cwd: str | Path) -> None:
    with store.write() as conn:
        conn.execute("DELETE FROM meta WHERE k = ?", (_state_key(cwd),))


# -- the model call -------------------------------------------------------
