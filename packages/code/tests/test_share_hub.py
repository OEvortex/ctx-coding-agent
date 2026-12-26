"""The Hub REST client and the upload stage that uses it (no huggingface_hub)."""

from __future__ import annotations

import base64
import gzip
import json
import sqlite3
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path

import pytest
from ctx.code.tools.share import hub, upload
from ctx.code.tools.share.upload import UploadUnavailableError


class _Response:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *args: object) -> bool:
        return False


def _http_error(code: int, url: str = "https://huggingface.co") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, "error", Message(), None)


def test_commit_files_sends_base64_files_with_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HF_TOKEN", "hf_test_token")
    calls: list[dict[str, object]] = []

    def fake_request(method: str, url: str, **kwargs: object) -> bytes:
        calls.append({"method": method, "url": url, **kwargs})
        return b'{"commitOid": "abc123"}'

    monkeypatch.setattr(hub, "_request", fake_request)
    result = hub.commit_files("org/dataset", {"a.jsonl": b'{"x": 1}\n'}, summary="upload")
    assert result == {"commitOid": "abc123"}
    assert len(calls) == 1
    call = calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "https://huggingface.co/api/datasets/org/dataset/commit/main"
    assert call["token"] == "hf_test_token"
    data = call["data"]
    assert isinstance(data, bytes)
    entries = [json.loads(line) for line in data.decode("utf-8").splitlines() if line]
    assert entries[0] == {"key": "header", "value": {"summary": "upload", "description": ""}}
    file_entry = entries[1]["value"]
    assert file_entry["path"] == "a.jsonl"
    assert file_entry["encoding"] == "base64"
    assert base64.b64decode(file_entry["content"]) == b'{"x": 1}\n'
    assert call["headers"] == {"Content-Type": "application/x-ndjson"}


def test_commit_without_a_token_fails_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hub, "resolve_token", lambda: None)
    with pytest.raises(hub.HubError, match="HF_TOKEN"):
        hub.commit_files("org/dataset", {"a": b"1"}, summary="upload")


def test_commit_creates_the_repo_when_the_endpoint_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(hub, "resolve_token", lambda: "hf_test_token")
    calls: list[tuple[str, str]] = []

    def fake_request(method: str, url: str, **kwargs: object) -> bytes:
        calls.append((method, url))
        if url.endswith("/commit/main") and len(calls) == 1:
            raise _http_error(404, url)
        if url.endswith("/api/repos/create"):
            return b"{}"
        return b'{"commitOid": "done"}'

    monkeypatch.setattr(hub, "_request", fake_request)
    result = hub.commit_files("org/dataset", {"a": b"1"}, summary="upload")
    assert result == {"commitOid": "done"}
    assert calls[1] == ("POST", "https://huggingface.co/api/repos/create")
    assert calls[2][1].endswith("/commit/main")


def test_download_file_targets_the_dataset_resolve_url(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, str]] = []

    def fake_urlopen(request, timeout=0):
        seen.append((request.get_method(), request.full_url))
        return _Response(b"hello")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert hub.download_file("org/dataset", "remote-manifest.jsonl") == b"hello"
    assert seen == [
        ("GET", "https://huggingface.co/datasets/org/dataset/resolve/main/remote-manifest.jsonl")
    ]


def test_upload_staged_commits_every_file_in_the_staging_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staging = tmp_path / "staging"
    (staging / "nested").mkdir(parents=True)
    (staging / "README.md").write_text("# card", encoding="utf-8")
    (staging / "nested" / "session.jsonl").write_text("{}\n", encoding="utf-8")
    captured: dict[str, object] = {}

    def fake_commit(repo: str, files: dict[str, bytes], **kwargs: object) -> dict[str, str]:
        captured["repo"] = repo
        captured["files"] = files
        captured["kwargs"] = kwargs
        return {}

    monkeypatch.setattr(hub, "commit_files", fake_commit)
    upload.upload_staged("org/dataset", staging, commit_message="my commit")
    assert captured["repo"] == "org/dataset"
    assert captured["files"] == {"README.md": b"# card", "nested/session.jsonl": b"{}\n"}
    assert captured["kwargs"] == {"summary": "my commit"}


def test_upload_staged_reports_hub_errors_as_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise hub.HubError("boom")

    monkeypatch.setattr(hub, "commit_files", fail)
    with pytest.raises(UploadUnavailableError, match="boom"):
        upload.upload_staged("org/dataset", tmp_path)


def test_download_remote_manifest_handles_missing_and_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    db = tmp_path / "remote.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE _manifest(file TEXT PRIMARY KEY, source_hash TEXT NOT NULL,"
        " redacted_hash TEXT NOT NULL, redaction_key TEXT NOT NULL)"
    )
    conn.execute("INSERT INTO _manifest VALUES('a.jsonl', 's', 'r', 'k')")
    conn.commit()
    conn.close()
    payload = gzip.compress(db.read_bytes())

    monkeypatch.setattr(hub, "download_file", lambda repo, filename: payload)
    remote = upload.download_remote_manifest("org/dataset", workspace)
    assert list(remote) == ["a.jsonl"]
    assert remote["a.jsonl"].redacted_hash == "r"
    assert (workspace / "remote.db").is_file()
    assert (workspace / "remote-manifest.jsonl").is_file()

    def missing(repo: str, filename: str) -> bytes:
        raise _http_error(404)

    monkeypatch.setattr(hub, "download_file", missing)
    assert upload.download_remote_manifest("org/dataset", workspace) == {}
    assert not (workspace / "remote-manifest.jsonl").exists()


def test_download_remote_manifest_treats_unauthorized_without_token_as_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(hub, "resolve_token", lambda: None)

    def unauthorized(repo: str, filename: str) -> bytes:
        raise _http_error(401)

    monkeypatch.setattr(hub, "download_file", unauthorized)
    assert upload.download_remote_manifest("org/dataset", workspace) == {}


def test_download_remote_manifest_names_a_rejected_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(hub, "resolve_token", lambda: "hf_bad")

    def unauthorized(repo: str, filename: str) -> bytes:
        raise _http_error(401)

    monkeypatch.setattr(hub, "download_file", unauthorized)
    with pytest.raises(UploadUnavailableError, match="HF_TOKEN"):
        upload.download_remote_manifest("org/dataset", workspace)


def test_stage_upload_builds_the_clean_ctx_agent_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ctx.code.tools.share.workspace import LocalEntry

    workspace = tmp_path / "ws"
    redacted = workspace / "redacted"
    redacted.mkdir(parents=True)
    session = redacted / "2026-12-26T09-00-00_abc123.jsonl"
    rows = [
        {"id": "m0", "type": "model_change", "model_id": "m", "provider": "p"},
        {"id": "r0", "type": "runtime_checkpoint", "text": "internal noise"},
        {
            "id": "m1",
            "type": "message",
            "timestamp": "2026-12-26T09:00:00+00:00",
            "message": {"role": "user", "content": "hello"},
        },
        {
            "id": "m2",
            "type": "message",
            "timestamp": "2026-12-26T09:00:01+00:00",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "running"},
                    {
                        "type": "tool_call",
                        "id": "call_1",
                        "name": "bash",
                        "arguments": {"command": "ls"},
                    },
                ],
            },
        },
        {
            "id": "m3",
            "type": "message",
            "timestamp": "2026-12-26T09:00:02+00:00",
            "message": {
                "role": "tool_result",
                "tool_call_id": "call_1",
                "tool_name": "bash",
                "content": [{"type": "text", "text": "README.md"}],
            },
        },
    ]
    session.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    plan = upload.UploadPlan(
        approved=[
            LocalEntry(
                file=session.name,
                source_file="",
                source_hash="sh",
                redaction_key="rk",
                redacted_hash="rh",
                entry_count=len(rows),
                findings=0,
                lines_with_findings=0,
            )
        ]
    )

    staging = upload.stage_upload(workspace, plan, {}, repo="org/ctx-agent", cwd="/proj")

    trace_file = staging / session.name
    assert trace_file.is_file()
    trace = [json.loads(line) for line in trace_file.read_text().splitlines()]
    assert trace[0]["type"] == "session"
    assert trace[0]["harness"] == "ctx-agent"
    assert trace[0]["id"] == "abc123"
    assert trace[1]["type"] == "message" and trace[1]["message"]["role"] == "user"
    assert trace[2]["message"]["toolCalls"][0]["function"] == {
        "name": "bash",
        "arguments": '{"command": "ls"}',
    }
    assert trace[3]["message"]["role"] == "tool"
    assert trace[3]["message"]["toolCallId"] == "call_1"
    assert trace[3]["message"]["content"] == "README.md"
    archive = staging / "ctx-agent.db.gz"
    assert archive.is_file()
    db = tmp_path / "roundtrip.db"
    db.write_bytes(gzip.decompress(archive.read_bytes()))
    conn = sqlite3.connect(db)
    sessions = conn.execute("SELECT id, model, provider, message_count FROM sessions").fetchall()
    meta = dict(conn.execute("SELECT k, v FROM meta").fetchall())
    messages = conn.execute(
        "SELECT role, content, tool_calls FROM messages ORDER BY seq"
    ).fetchall()
    manifest = conn.execute("SELECT file, redacted_hash FROM _manifest").fetchall()
    conn.close()
    assert sessions == [("abc123", "m", "p", 3)]
    assert meta["harness"] == "ctx-agent"
    assert messages[0][0] == "user" and messages[0][1] == "hello"
    assert messages[1][0] == "assistant"
    assert messages[1][2] == 'bash({"command": "ls"})'
    assert manifest == [(session.name, "rh")]
    card = (staging / "README.md").read_text(encoding="utf-8")
    assert "ctx-agent" in card
    assert not any(word.lower() == "pi" for word in card.split())
