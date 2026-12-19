"""One-way import of legacy JSONL sessions into ctx.db."""

from __future__ import annotations

import builtins
import contextlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from ctx.core import store

from .entries import MessageEntry, SessionEntry, SessionHeader, SessionInfo
from .store import _entry_name, _entry_parent, _message_preview, _parse_session_file


def _info_from_row(row: dict[str, Any]) -> SessionInfo | None:
    try:
        created = datetime.fromisoformat(row["created"]) if row.get("created") else None
        modified = datetime.fromisoformat(row["modified"]) if row.get("modified") else created
    except (TypeError, ValueError):
        return None
    if created is None or modified is None:
        return None
    return SessionInfo(
        id=row["id"],
        path=Path(row["path"]),
        cwd=row["cwd"],
        name=row.get("name"),
        created=created,
        modified=modified,
        message_count=int(row.get("message_count") or 0),
        first_message=row.get("first_message") or "(no messages)",
        parent_session_id=row.get("parent_id"),
    )


def _import_meta(
    path: Path, header: SessionHeader, entries: builtins.list[SessionEntry]
) -> dict[str, Any]:
    message_count = 0
    first_message: str | None = None
    name: str | None = None
    parent_id: str | None = None
    for entry in entries:
        if isinstance(entry, MessageEntry):
            message_count += 1
            if entry.message.role == "user" and not first_message:
                first_message = _message_preview(entry.message)
        name = _entry_name(entry) or name
        parent_id = _entry_parent(entry) or parent_id
    modified = entries[-1].timestamp if entries else header.timestamp
    return {
        "path": str(path),
        "id": header.id,
        "cwd": header.cwd,
        "slug": path.parent.name,
        "created": header.timestamp,
        "modified": modified,
        "name": name,
        "parent_id": parent_id,
        "first_message": first_message,
        "message_count": message_count,
        "system_prompt": header.system_prompt,
        "tools": json.dumps(header.tools) if header.tools else None,
        "initial_thinking_level": header.initial_thinking_level,
    }


def import_session_file(path: Path) -> bool:
    """Move one legacy JSONL log into the database, then park the file.

    Returns ``False`` when the log is already known or cannot be parsed. The
    file is renamed to ``*.imported`` rather than deleted: it is the only copy
    of a transcript an older build could still read, and renaming costs nothing.
    """
    where = str(path)
    if store.session_meta(where) is not None:
        return False
    header, entries = _parse_session_file(path)
    if header is None:
        return False
    meta = _import_meta(path, header, entries)
    # Live sessions are counted from their entries, so any ledger row this
    # file already contributed becomes a duplicate the moment it imports.
    root = path.parent.parent
    try:
        ledger_key = path.relative_to(root).as_posix()
    except ValueError:
        ledger_key = path.as_posix()
    with store.write() as conn:
        store.put_session(meta, conn)
        for seq, entry in enumerate(entries):
            store.put_entry(where, seq, entry.model_dump(mode="json"), conn)
        conn.execute("DELETE FROM usage_day WHERE file_key = ?", (ledger_key,))
        conn.execute("DELETE FROM usage_file WHERE key = ?", (ledger_key,))
    with contextlib.suppress(OSError):
        path.rename(path.with_name(path.name + ".imported"))
    return True


def import_legacy_sessions(sessions_dir: Path) -> None:
    """Import one project folder's logs the first time anything reads it."""
    flag = f"sessions_imported:{sessions_dir.name}"
    if store.get_meta(flag) == "1":
        return
    for path in sorted(sessions_dir.glob("*.jsonl")):
        with contextlib.suppress(Exception):
            import_session_file(path)
    store.set_meta(flag, "1")
