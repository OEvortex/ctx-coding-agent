"""Build the clean ``ctx-agent.db`` training dataset from approved sessions."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any

DATASET_DB = "ctx-agent.db"

SCHEMA = """
CREATE TABLE sessions (
    id TEXT PRIMARY KEY,
    name TEXT,
    created TEXT,
    modified TEXT,
    model TEXT,
    provider TEXT,
    message_count INTEGER NOT NULL DEFAULT 0,
    first_message TEXT
);
CREATE TABLE messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    seq INTEGER NOT NULL,
    parent_id TEXT,
    role TEXT NOT NULL,
    timestamp TEXT,
    content TEXT,
    tool_name TEXT,
    tool_call_id TEXT,
    tool_calls TEXT
);
CREATE INDEX messages_session_seq ON messages(session_id, seq);
CREATE TABLE meta (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
CREATE TABLE _manifest (
    file TEXT PRIMARY KEY,
    source_hash TEXT NOT NULL,
    redacted_hash TEXT NOT NULL,
    redaction_key TEXT NOT NULL
);
"""


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        with suppress(json.JSONDecodeError):
            parsed = json.loads(line)
            if isinstance(parsed, dict):
                entries.append(parsed)
    return entries


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return "" if content is None else str(content)
    parts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            parts.append(str(block))
            continue
        kind = block.get("type")
        if kind in ("text", "input_text", "output_text"):
            text = block.get("text")
            if text:
                parts.append(str(text))
        elif kind == "image":
            parts.append("[image]")
        elif kind == "tool_result":
            parts.append(_text_of(block.get("content")))
    return "\n".join(part for part in parts if part)


def _tool_calls(content: Any) -> str:
    if not isinstance(content, list):
        return ""
    calls: list[str] = []
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_call":
            continue
        name = str(block.get("name") or "tool")
        arguments = block.get("arguments")
        if isinstance(arguments, str):
            args = arguments
        else:
            args = json.dumps(arguments or {}, ensure_ascii=False)
        calls.append(f"{name}({args})")
    return "\n".join(calls)


def _session_id(name: str, meta: dict[str, Any] | None) -> str:
    if meta and meta.get("id"):
        return str(meta["id"])
    stem = name[:-6] if name.endswith(".jsonl") else name
    return stem.split("_", 1)[-1] if "_" in stem else stem


def _session_metadata(
    name: str, source_file: str, entries: list[dict[str, Any]]
) -> dict[str, Any]:
    meta: dict[str, Any] | None = None
    if source_file:
        with suppress(Exception):
            from ctx.core import store

            meta = store.session_meta(source_file)
    messages = [entry for entry in entries if entry.get("type") == "message"]
    first_message = ""
    for entry in messages:
        message = entry.get("message")
        if isinstance(message, dict) and message.get("role") == "user":
            first_message = _text_of(message.get("content"))[:200]
            if first_message:
                break
    model = ""
    provider = ""
    for entry in entries:
        if entry.get("type") == "model_change":
            model = str(entry.get("model_id") or "")
            provider = str(entry.get("provider") or "")
    created = meta.get("created") if meta else None
    modified = meta.get("modified") if meta else None
    if created is None:
        created = next(
            (entry.get("timestamp") for entry in entries if entry.get("timestamp")), None
        )
    if modified is None:
        modified = next(
            (entry.get("timestamp") for entry in reversed(entries) if entry.get("timestamp")),
            created,
        )
    return {
        "id": _session_id(name, meta),
        "name": (meta or {}).get("name"),
        "created": created,
        "modified": modified,
        "model": model or None,
        "provider": provider or None,
        "message_count": len(messages),
        "first_message": first_message or None,
    }


def _message_rows(session_id: str, entries: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    rows: list[tuple[Any, ...]] = []
    seq = 0
    for entry in entries:
        if entry.get("type") != "message":
            continue
        message = entry.get("message")
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "assistant")
        content = message.get("content")
        text = _text_of(content)
        calls = _tool_calls(content)
        if role == "assistant" and not text and not calls:
            continue
        rows.append(
            (
                str(entry.get("id") or f"{session_id}:{seq}"),
                session_id,
                seq,
                entry.get("parent_id"),
                role,
                entry.get("timestamp"),
                text,
                message.get("tool_name"),
                message.get("tool_call_id"),
                calls or None,
            )
        )
        seq += 1
    return rows


def _epoch_ms(value: Any) -> int | None:
    if not isinstance(value, str) or not value:
        return None
    with suppress(ValueError):
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            return int(parsed.timestamp() * 1000)
        return int(parsed.timestamp() * 1000)
    return None


def _sts_tool_calls(content: Any) -> list[dict[str, Any]]:
    if not isinstance(content, list):
        return []
    calls: list[dict[str, Any]] = []
    for index, block in enumerate(content):
        if not isinstance(block, dict) or block.get("type") != "tool_call":
            continue
        arguments = block.get("arguments")
        if not isinstance(arguments, str):
            arguments = json.dumps(arguments or {}, ensure_ascii=False)
        calls.append(
            {
                "id": str(block.get("id") or f"call_{index}"),
                "function": {"name": str(block.get("name") or "tool"), "arguments": arguments},
            }
        )
    return calls


def _sts_reasoning(content: Any) -> str:
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") in ("thinking", "reasoning"):
            text = block.get("thinking") or block.get("text")
            if text:
                parts.append(str(text))
    return "\n".join(parts)


def build_sts_trace(name: str, source_file: str, entries: list[dict[str, Any]]) -> str:
    """One Hugging Face Session Trace Simple Format document for a session."""
    meta = _session_metadata(name, source_file, entries)
    header: dict[str, Any] = {"type": "session", "harness": "ctx-agent", "id": meta["id"]}
    for key in ("name", "created", "modified", "model", "provider"):
        if meta.get(key):
            header[key] = meta[key]
    lines = [json.dumps(header, ensure_ascii=False)]
    for entry in entries:
        if entry.get("type") != "message":
            continue
        message = entry.get("message")
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "assistant")
        content = message.get("content")
        text = _text_of(content)
        payload: dict[str, Any]
        if role == "tool_result":
            payload = {"role": "tool", "content": text}
            if message.get("tool_call_id"):
                payload["toolCallId"] = str(message["tool_call_id"])
        elif role == "assistant":
            payload = {"role": "assistant", "content": text}
            calls = _sts_tool_calls(content)
            if calls:
                payload["toolCalls"] = calls
            reasoning = _sts_reasoning(content)
            if reasoning:
                payload["reasoningContent"] = reasoning
        else:
            payload = {"role": role, "content": text}
        timestamp = _epoch_ms(entry.get("timestamp"))
        if timestamp is not None:
            payload["timestamp"] = timestamp
        model = message.get("model")
        if model:
            payload["model"] = str(model)
        lines.append(json.dumps({"type": "message", "message": payload}, ensure_ascii=False))
    return "\n".join(lines) + "\n"


def build_database(
    sessions: list[tuple[str, Path, str]],
    *,
    out: Path,
    manifest: Iterable[Any] | None = None,
    on_progress: Callable[[Any], None] | None = None,
) -> Path:
    """Write the training database from ``(name, redacted_path, source_file)``."""
    from .pipeline import ProgressUpdate

    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    conn = sqlite3.connect(out)
    try:
        conn.executescript(SCHEMA)
        conn.executemany(
            "INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)",
            [("harness", "ctx-agent"), ("format", "ctx-agent-sessions-v1")],
        )
        total = len(sessions)
        for index, (name, redacted_path, source_file) in enumerate(sessions, 1):
            if on_progress is not None:
                update = ProgressUpdate(
                    action="upload", current=index, total=total, detail=f"packing {name}"
                )
                with suppress(Exception):
                    on_progress(update)
            entries = _read_jsonl(redacted_path)
            meta = _session_metadata(name, source_file, entries)
            conn.execute(
                "INSERT OR REPLACE INTO sessions(id, name, created, modified, model, provider,"
                " message_count, first_message) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    meta["id"],
                    meta["name"],
                    meta["created"],
                    meta["modified"],
                    meta["model"],
                    meta["provider"],
                    meta["message_count"],
                    meta["first_message"],
                ),
            )
            conn.execute("DELETE FROM messages WHERE session_id = ?", (meta["id"],))
            conn.executemany(
                "INSERT OR REPLACE INTO messages(id, session_id, seq, parent_id, role, timestamp,"
                " content, tool_name, tool_call_id, tool_calls)"
                " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                _message_rows(meta["id"], entries),
            )
        _write_manifest(conn, list(manifest or ()))
        conn.commit()
    finally:
        conn.close()
    return out


def _write_manifest(conn: sqlite3.Connection, rows: list[Any]) -> None:
    for entry in rows:
        conn.execute(
            "INSERT OR REPLACE INTO _manifest(file, source_hash, redacted_hash, redaction_key)"
            " VALUES(?, ?, ?, ?)",
            (entry.file, entry.source_hash, entry.redacted_hash, entry.redaction_key),
        )


def read_manifest(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    conn = sqlite3.connect(path)
    try:
        rows = conn.execute(
            "SELECT file, source_hash, redacted_hash, redaction_key FROM _manifest"
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [
        {"file": row[0], "source_hash": row[1], "redacted_hash": row[2], "redaction_key": row[3]}
        for row in rows
    ]
