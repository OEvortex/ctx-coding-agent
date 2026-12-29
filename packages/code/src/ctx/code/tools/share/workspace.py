"""Workspace state for the share pipeline: manifests, hashes and paths.

The workspace is what makes repeated runs cheap. Three manifests answer three
different questions:

- ``manifest.local.jsonl``  -- what this machine has already processed
- ``remote-manifest.jsonl`` -- what the dataset already holds
- ``manifest.jsonl``        -- the published index

Each entry carries a ``redaction_key``: a digest of the source file, the secret
set and the image policy. If the key still matches, the work is already done;
if anything that affects the output changed, the key changes with it.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

WORKSPACE_CONFIG_FILE = "workspace.json"
LOCAL_MANIFEST_FILE = "manifest.local.jsonl"
REMOTE_MANIFEST_FILE = "manifest.jsonl"
REMOTE_MANIFEST_CACHE_FILE = "remote-manifest.jsonl"
REJECT_FILE = "reject.txt"

#: Bump when the redaction output changes shape, so old caches are invalidated.
REDACTION_VERSION = 1

#: Subdirectories the pipeline writes into.
WORKSPACE_DIRS = ("redacted", "reports", "review", "review-chunks", "images")


@dataclass(frozen=True)
class WorkspaceConfig:
    cwd: str
    repo: str
    no_images: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"cwd": self.cwd, "repo": self.repo, "noImages": self.no_images}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WorkspaceConfig:
        return cls(
            cwd=str(data.get("cwd", "")),
            repo=str(data.get("repo", "")),
            no_images=bool(data.get("noImages", False)),
        )


@dataclass(frozen=True)
class LocalEntry:
    file: str
    source_file: str
    source_hash: str
    redaction_key: str
    redacted_hash: str
    entry_count: int
    findings: int
    lines_with_findings: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "source_file": self.source_file,
            "source_hash": self.source_hash,
            "redaction_key": self.redaction_key,
            "redacted_hash": self.redacted_hash,
            "entry_count": self.entry_count,
            "findings": self.findings,
            "lines_with_findings": self.lines_with_findings,
        }


@dataclass(frozen=True)
class RemoteEntry:
    file: str
    source_hash: str
    redacted_hash: str
    redaction_key: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "file": self.file,
            "source_hash": self.source_hash,
            "redacted_hash": self.redacted_hash,
        }
        if self.redaction_key:
            out["redaction_key"] = self.redaction_key
        return out


def workspace_path(workspace: str | Path, *segments: str) -> Path:
    return Path(workspace).joinpath(*segments)


def ensure_workspace_dirs(workspace: str | Path) -> None:
    root = Path(workspace)
    root.mkdir(parents=True, exist_ok=True)
    for name in WORKSPACE_DIRS:
        (root / name).mkdir(parents=True, exist_ok=True)


def write_config(workspace: str | Path, config: WorkspaceConfig) -> None:
    path = workspace_path(workspace, WORKSPACE_CONFIG_FILE)
    path.write_text(json.dumps(config.to_dict(), indent=2) + "\n", encoding="utf-8")


def read_config(workspace: str | Path) -> WorkspaceConfig:
    path = workspace_path(workspace, WORKSPACE_CONFIG_FILE)
    if not path.is_file():
        raise FileNotFoundError(f"missing workspace config: {path} (run `/share init` first)")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"invalid workspace config: {path}")
    return WorkspaceConfig.from_dict(data)


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def sha256_text(text: str) -> str:
    return f"sha256:{hashlib.sha256(text.encode('utf-8')).hexdigest()}"


def redaction_key(source_hash: str, secrets_hash: str, no_images: bool) -> str:
    images = "no-images" if no_images else "keep-images"
    return f"v{REDACTION_VERSION}:{source_hash}:{secrets_hash}:{images}"


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    file = Path(path)
    if not file.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            rows.append(parsed)
    return rows


def write_jsonl(path: str | Path, rows: list[dict[str, Any]]) -> None:
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(json.dumps(row) for row in rows)
    file.write_text(body + "\n" if body else "", encoding="utf-8")


def load_local_manifest(workspace: str | Path) -> dict[str, LocalEntry]:
    entries: dict[str, LocalEntry] = {}
    for row in read_jsonl(workspace_path(workspace, LOCAL_MANIFEST_FILE)):
        try:
            entry = LocalEntry(
                file=str(row["file"]),
                source_file=str(row["source_file"]),
                source_hash=str(row["source_hash"]),
                redaction_key=str(row["redaction_key"]),
                redacted_hash=str(row["redacted_hash"]),
                entry_count=int(row.get("entry_count", 0)),
                findings=int(row.get("findings", 0)),
                lines_with_findings=int(row.get("lines_with_findings", 0)),
            )
        except (KeyError, TypeError, ValueError):
            continue
        entries[entry.file] = entry
    return entries


def save_local_manifest(workspace: str | Path, entries: dict[str, LocalEntry]) -> None:
    rows = [entry.to_dict() for entry in sorted(entries.values(), key=lambda e: e.file)]
    write_jsonl(workspace_path(workspace, LOCAL_MANIFEST_FILE), rows)


def load_remote_manifest(path: str | Path) -> dict[str, RemoteEntry]:
    entries: dict[str, RemoteEntry] = {}
    for row in read_jsonl(path):
        try:
            entry = RemoteEntry(
                file=str(row["file"]),
                source_hash=str(row["source_hash"]),
                redacted_hash=str(row["redacted_hash"]),
                redaction_key=str(row.get("redaction_key", "")),
            )
        except (KeyError, TypeError, ValueError):
            continue
        entries[entry.file] = entry
    return entries


def load_reject_set(workspace: str | Path) -> set[str]:
    path = workspace_path(workspace, REJECT_FILE)
    if not path.is_file():
        return set()
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def add_reject(workspace: str | Path, name: str) -> None:
    path = workspace_path(workspace, REJECT_FILE)
    existing = load_reject_set(workspace)
    if name in existing:
        return
    existing.add(name)
    path.write_text("\n".join(sorted(existing)) + "\n", encoding="utf-8")
